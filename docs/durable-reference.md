# Pinned durable reference verification

The verification tools execute Pi durable **release 1.12.0**, commit
`145f6b3a1f9239e82e587ad60a17290227ae1b55`, tree
`c7f3243975e004348e8e9e9fb9fa6f6084110c14`. DE01a introduced actual Session,
MemoryStorage and document execution; landed DE01b1 added real faux-provider/tool
and context-head scenarios. Landed DE01b2 added SQLite recovery, durable abort and two
exported Node environment scenarios. These verify reference reproducibility and the oracle.
The full campaign remains **OPEN**, as do all P01–P43 parent rows; bounded
native Storage/Session and Product slices have landed. The separate DE02a1 value/record comparison below now imports native
value DTOs; the six-family DE01 scripts remain verification-only. Product code
never imports a reference runner. Earlier dated 1.3, 1.4 and 1.5 evidence is historical, not a rerun on 1.12.0; see the [1.4 bridge](specs/2026-10-29-durable-release-1.4-bridge.md).

Since 2026-12-28 pipy durable ports Pi 1.12.0
([1.12 bridge](specs/2026-12-28-durable-release-1.12-bridge.md)), and since
2026-12-29 the runner and every phase execute that release
([dispositions](#release-112-dispositions)).

On 2026-11-03 the owner moved the campaign target to literal release 1.5.0.
Bridge sub-slice R15-1a moved the runtime pin from Node v26.12.0 to v26.13.0
(npm stays 11.20.0) on the release 1.4.0 reference. R15-1b then pinned release
1.5.0 in the runner and every manifest (the CI job fetches the runner's pin),
moved the drivers to the 1.5 API and replaced every expected capture that 1.5
changes with the capture of an actual 1.5 run. Each phase of the 1.4 chain has
one recorded [disposition](#release-15-dispositions-r15-1b); see the
[1.5 bridge](specs/2026-11-03-durable-release-1.5-bridge.md).

## The current reference (Pi 1.12.0)

`scripts/durable_pi_current.py` builds a verified reference of the same release
as `durable_pi_comparison.py`, but runs no case, so it is quicker. Six phases
need no more than that. With Node 26.13.0 first on `PATH`:

```sh
uv run python scripts/durable_pi_current.py reference \
  --pi-source /path/to/pi-mono --output "$scratch/current"
```

It archives the pinned commit into a new folder, checks the commit, the tree,
the versions of `pi-durable` and `pi-codemode`, Node and npm, installs the
locked dependencies without scripts, and writes `run.json` with the digests of
the archive and of the inventories of all files. It runs no case. Exit 0 means
verified, 2 invalid. A phase takes the folder as `--reference` and refuses it
when the layout, the receipt, a listed file, an installed dependency or one of
its own pinned sources differs.

These captures were taken from it on 2026-12-28:

| Phase or fixture | Compared with the 1.5.0 capture |
| --- | --- |
| `tool-search-v1` (ranking and scenarios) | no value changed; the ranking moved to `packages/codemode/src/ranking.ts` |
| `codemode-output-v1` | no value changed; the driver's writer returns 1.12's tagged results |
| `codemode-models-v1` | no value changed |
| `env-conformance-suite-v1` | no value changed |
| `coding-tools-v1` | paths with `@`, image diagnostics that name the file, the shells' new descriptions and explicit output limits, and `POWERSHELL_TELEMETRY_OPTOUT`. The exceptions the native test declared for them are gone |
| `storage-jsonl-v1` | flushes of the directory, recorded since the move, and an empty append to `main.jsonl` when a store is opened with `fsync` ([declared](durable-storage-jsonl.md#comparison-with-pi-storage-jsonl-v1)) |
| `coding-edit-v1`, `coding-read-v1`, `jsonl-format-v1`, `pi-schema-arguments-v1`, `telemetry-schema-v1` (no phase script) | no value changed |

## Release 1.12 dispositions

The baseline acceptance and all 38 phases passed against release 1.12.0 on
2026-12-29. Expected values come only from those runs. What changed against
1.5.0 beyond the table above:

- `harness-round-v1` and `tool-recovery-v1` (baseline traces): the versions of
  `pi.generation` (3) and `pi.tool` (5), new IDs, and a call's `durationMs`.
  The other four traces match the 1.5.0 ones.
- `generation-b-v1`: the version of `pi.tool`. pipy numbers its own, so the
  phase maps pipy's current version to Pi's.
- Every trace with a paid answer: Pi multiplies the output tokens by the rate
  before it divides by a million. The cost differs in the last bit, and pipy
  now computes it in the same order.
- `storage-sqlite-d2-v1`: Pi's SQLite no longer finds a name with a lone
  surrogate. Eight more declared points; pipy finds it, as in bridge row B07.
  Pi removed the exported conformance case for it, so 20 of the 21 remain.
- `session-documents-a-v1` and `session-checkpoints-j-v1`: Pi refuses an empty
  document key (B07). The recipes use another key and are captured again.
- `telemetry-v1` and the phases not named here: no value changed. Module lists
  follow Pi's new files.

- The 25 small captures without a phase script (four `de17-*`, and 21 from the
  drivers in `scripts/durable_reference/cases/`, from `answer-thinking` to
  `watches-views`) were run again on 1.12.0. Only `model-identity` changed: Pi
  adds `"client": "pi-durable"` to the identity, which it sends to pi.dev only.
  pipy never calls pi.dev and
  [leaves it out](specs/2026-12-28-durable-release-1.12-bridge.md#left-out).

Still at 1.5.0: the [frozen parity inventory](#frozen-parity-inventory-de45a),
whose newer changes the 1.12 bridge lists, the group-commit probe
(`scripts/durable_group_commit_probe.py`, evidence for deviation D1), and the
one-time probes outside `cases/` (`cascade`, `fail_fast`, `held_mark`,
`owner_mark`, `public_abort`, `restart_abandonment`, `waits`). They were not run
again. To repeat one of the last, use a checkout of pipy from before 2026-12-29:
its runner still builds the 1.5.0 snapshot.

## Release 1.5 dispositions (R15-1b)

History, of the release 1.5.0 pin. Expected values came only from actual release 1.5.0 runs: the six baseline
traces, the session-checkpoint fixture and the typed-document unit capture are
1.5 captures, and a 1.5 run reproduced the SQLite unit capture byte for byte.
No expected value comes from native output. The chain is now the baseline
acceptance and 31 phases.

- **Passes under its declared projection.** `values-records-a1`,
  `memory-current-base-a2b-v1`, `storage-sqlite-d2-v1`, `draft-tracker-v1`,
  `storage-current-deltas-v1`, `delta-ops-v1`, `env-line-scan-v1`,
  `session-checkpoints-j-v1`, `task-creation-a-v1`, `task-runtime-b-v1`,
  `tool-execution-b-v1`, `inspection-v1`, `product-session-v1`,
  `normal-details-v1`, `retained-tool-reporting-v1`,
  `interrupted-tool-continuation-v1`, `task-definition-publication-idle-v1`,
  `task-orphan-task-too-old-v1`, `task-orphan-missing-migration-v1` and
  `task-ordinary-owned-live-v1`. The drivers use the 1.5 spellings:
  `commitWrites()` or a receipt-recording batch proxy for direct Storage
  commits, `observeCommits(observer)`, the `{ kind }` Session and watch ends,
  reports tagged by `kind`, watch calls that carry the value, pi-schema tool
  schemas instead of pi-ai `Type`, and `pending` for the inspection state. A
  Usage cost's `totalFromProvider: false` is dropped before usage is compared,
  because pi-ai means a catalog estimate by both absent and false. On SQLite the
  session-checkpoint reference now starts a child commit that a checkpoint
  callback queued before the parent's publication (group commit), while native
  keeps it after
  ([deviation D1](specs/2026-11-03-durable-release-1.5-bridge.md#deviation-d1-the-session-line-stays-held-through-storage)).
- **Re-derived over a 1.5 surface.** `completed-projection-b-v1` observes
  automatic delivery and reconnect through the conversation watch alone,
  because 1.5 removed `watchEvents()` (bridge U32). The session-guard scenario
  `reentrant-report` now fails the Session with a fatal read, because 1.5 no
  longer reports a guard-only commit failure (U07, U08).
- **Withdrawn because the upstream surface is gone (successor R15-2).** The
  phases `restart-parking-v1` and `task-product-retry-enable-v1`; the
  `parked-migration` case of `task-migration-cold-v1`; four of the five cases
  of `restart-policy-live-v1` (only `same-unlimited` remains); and the
  `sqlite-parked-control` case of `task-orphan-missing-definition-v1` and of
  `task-orphan-failed-migration-v1`. Each relied on restart parking,
  `retryTask()` or the `restart_limit` blocked reason (U01). The remaining cases
  of those four phases pass, and the parked controls of
  `task-orphan-task-too-old-v1` and `task-orphan-missing-migration-v1` still
  pass and stay. A withdrawn phase's manifest is a closed retirement record that
  the baseline acceptance checks, a withdrawn case is listed with its reason
  under `retired_cases` in its phase's comparison scope, and
  `task-migration-cold-v1` now follows `interrupted-tool-continuation-v1`. The
  guard mutant `commit-exempt` is withdrawn as well (successor R15-3): 1.5 does
  not report a guard-only commit failure, so an unreported one is no mutant.
  R15-3 added its successor, the mutant `commit-guard-fatal`: a guard that
  fails and reports the Session for a commit failure, as 1.4 did.
  The successors come from actual 1.5 runs: R15-2b added the `safe_limit` case
  of `interrupted-tool-continuation-v1`, R15-2c re-added the four
  `restart-policy-live-v1` cases, and R15-2d re-added the migration and orphan
  cases. Native tests kept the parking behavior until R15-2c removed it.
- **Declared divergences.** A phase whose native side has not caught up with a
  1.5 change declares each difference: its path, the owning slice and bridge
  row, and the SHA256 of the exact value each side shows. A declaration masks
  only that exact pair, and a passing run requires every declaration to match,
  so a declaration has to go when its owner lands.
  - `session-guard-b1b-v1` matches Pi across all scenarios. The 15 former
    report-kind differences closed with the tagged Session reporter (U34).
  - `session-commit-b3-v1` has 42 declared scenario/mode pairs where Pi
    serves records from its Session cache (DE27/DE28/DE45, U18). Both native
    modes deliver the same stored commit once to the host before an own
    observer's error closes the Session, matching Pi (U16).
  - `session-documents-a-v1`: two Storage read counts that the cache lowers
    (U18).
  - `canonical-checkpoint-b-v1`: three result leaves that keep the negative
    zero the cache serves (U18).
  - `generation-b-v1`: the `pi.tool` task of the unoffered call (DE25, U46).
  - DE17 closes the two U04 leaves of `headless-cli-v1`. Both sides end the prepared P16 case before transport with retries disabled.

A declared divergence is an open item of its owner and never closes a row. The
`pi_anchor` fields of the session recipes name the release 1.4.0 lines each
recipe was derived from; they are provenance, not 1.5 line numbers. All 43 P
rows remain OPEN.

## Reproduction

Use a POSIX host with Git, tar, **Node v26.13.0, npm 11.20.0**, supported Python,
registry access and a local Git checkout root containing the exact pinned
commit. These runtime versions are deliberately stricter than upstream's Node
>=22.19.0 minimum; `RUNTIME` in `scripts/durable_reference_contract.py` is the
one pin that the runner and every comparison phase check. Native producers
attest only repository sources under `src/`, `tests/` and `scripts/` as their
imports, so a virtual environment inside the checkout is not producer source. No provider credentials, login, paid model or CLI wrapper is
used. Run with normal caller HOME; the runner creates a private synthetic child
HOME/cache/npm configuration and does not propagate provider or Node injection
variables.

```sh
scratch="$(mktemp -d /tmp/pipy-durable-reference.XXXXXX)"
uv run python scripts/durable_pi_comparison.py reference \
  --pi-source /Users/jochen/src/pi-mono --output "$scratch/reference"
uv run pytest tests/durable/test_pi_comparison.py \
  tests/durable/test_pi_comparison_cases.py -q
node tests/durable/test_reference_codec.mts
uv run python scripts/durable_pi_comparison.py compare \
  tests/fixtures/durable/harness-round-v1.json \
  "$scratch/reference/harness-round-v1/trace.json"
```

The standalone codec regression uses the pinned Node v26.13.0 and imports the
actual MTS encoder. It verifies dense undefined/null/literal-marker distinctions
and rejects sparse arrays. Ordinary pytest does not launch Node or require a
host Node version. DE01b3's mandatory reference CI must explicitly run this
codec command alongside fresh acceptance. This mandatory hosted job remains
DE01b3b; a local pass does not establish pushed-job evidence.

`reference` always runs all six registered case families, serially in fresh child
processes and fresh storage/faux state, following one locked installation.
`--output` must be a new owner-only directory outside upstream; its parent must
exist. The upstream argument must name a checkout root, not a package directory
or bare repository. The runner uses read-only `git archive` of the exact commit
and original `package-lock.json`, then `npm ci --ignore-scripts --no-audit
--no-fund` inside the private snapshot. It never uses the upstream working tree,
node_modules or build products and never installs, checks out or builds there.
Every archived file is hashed before installation and verified unchanged after
installation and each case. Complete evidence is retained until explicitly
removed by its owner. Each command has a deadline (900 seconds installation,
60 seconds per case, 120 seconds otherwise); timeout/interruption kills and
reaps the child process group.

For `reference`, exit **0** requires all six complete real case families to match; **1** means complete,
valid evidence has a semantic mismatch; **2** means invalid/unavailable evidence
or a failed prerequisite/child. No missing case, runtime, dependency, source,
input, fixture or module can become a successful skip. Standalone `compare`
compares supplied traces and does not independently attest their provenance.
Malformed lock objects and resolution records are invalid evidence, not valid
mismatches. Existing ordinary Python CI does not run the durable reference.

## Closed manifest and source provenance

Manifest integer version **3** has shared reference/runtime identities, exact
`adapters` and `comparison` hash maps, exactly six unique `cases`, and OPEN
Python/parity status. Each case pins input/expected paths and SHA-256, trace and
projection versions, entrypoint, required loaded source anchors, and exact
source/test identity and hash. Unknown fields, versions, cases, profiles,
destinations, duplicates, aliases, unsafe paths, missing files and drift reject.
Serializable inputs contain only explicitly scripted synthetic values.

Each phase script's `configuration()` (identity, closure and parent pins,
declared `comparison_scope`) also runs in ordinary pytest:
`tests/durable/test_comparison_configurations.py` calls it for every
`scripts/durable_*_comparison.py` that defines one, so a manifest that drifts
from its script fails without the Pi reference.

`just durable-repin` recomputes the repository pins after a change to a pinned
file: each closure's file digests and key set, the parent manifests' digests
and the tool-details inventory's current digests. It never touches upstream
references, recorded runs, receipts or measured values, and it is no evidence
that a comparison ran again. `just durable-repin --check` only reports.

The driver preloads pinned
`packages/coding-agent/src/experimental/source-resolver.ts` with `node --import`.
Its module hook refuses nonlocal modules and paths outside the snapshot. Every
recorded file belongs to exactly one checked provenance class:

- Original archived source, with original inventory membership and exact hash.
  Workspace `@earendil-works/*` imports must resolve to `packages/` source and
  may contain **no** `node_modules` component.
- An exact caller adapter artifact from the eight-file manifest map: driver,
  tagged-value contract, the five trace case modules and the storage workload. Copied hashes are checked
  after each case; archive collisions refuse. This is no directory exception:
  undeclared helpers or newly invented `packages/` files reject.
- A physically installed locked registry dependency, with matching package
  version, resolved URL, integrity/link evidence and module hash unchanged from
  the post-install dependency inventory. npm checks archive integrity during
  installation. No global or upstream node_modules can supply a missing module.

The driver starts before its own hook; its exact copied hash is attested
separately. The preloaded source resolver is also explicitly source-hashed.
All three Python verification artifacts are manifest-hashed before and after the run.
The separate closed verification inventory also hashes all four Python test modules
and the permanent Node codec test. Manifest3 separately binds the one workload
input/name/module contract, four oracle identities and coverage index; no timing
result is a committed expected fixture.
The exact manifest byte hash is captured before validation and must remain the
same after execution; updating a golden and its manifest hash mid-run cannot
attest a different configuration from the one actually compared.
Node builtins are runtime-internal, identified by the exact Node runtime pin;
they are not claimed to be archived workspace files.

Four precisely named, already-extraneous records in the pinned lock are copied
by npm into its hidden lock but not installed. They are recorded separately as
`absent_extraneous_lock_records`, never as present or usable dependencies. This
is no general missing-dependency allowance: an actual resolution through any
such record fails.

## Trace versions and retained observations

`kernel-memory-v1.json` keeps the DE01a envelope: `schema_version: 1`,
`case_id`, `normalization: "finite-json-v1"` and ordered `steps`, each with
`op`/`value`. Its capture has eleven steps: absent read,
conversation creation, full commit publications (tagged `kind: "stored"`, their
document changes `kind: "change"`) with Chord operations, document
commit/rollback error, detached earlier/current history, storage read, the
commit observer's end and close. IDs and commit sequences stay actual. Its reserved `{"$undefined": true}` marker remains a v1
representation; Chord wire encoding is reference data, not Python product API.

New cases use integer trace version **2**, the same envelope plus
`codec: "tagged-js-v1"`, and one registered observation step:

| Case / profile | Actual observations |
| --- | --- |
| `harness-round-v1` / `harness-identity-v1` | Settled submission; complete oldest-first history and terminal task records; actual invocation args/count; two full provider request message lists with selected session/cache options; ProviderDoc, UsageDoc and session usage, LiveDoc, reports, faux counters and close |
| `context-heads-v1` / `context-identity-v1` | Complete raw history, first reset-headed and final summary-headed ContextViews (head, entries, contributions, messages), requested final cutoff and close |
| `tool-recovery-v1` / `recovery-identity-v1` | Four stored/current safety variants; actual SQLite close/reopen; admission, before-close/reopened task/history/provider/live facts, final tasks/history/usage/requests, correlated execute facts/counts, fixture timer facts and both closes |
| `durable-abort-v1` / `abort-identity-v1` | Actual task admission/running/mark publications with commit sequences, cancellation continuation, late memo/commit outcomes and errors, callback-entry flag, fresh abort invocation/current task, final task/history and close |
| `env-conformance-v1` / `env-path-time-v1` | Two exact exported cases against actual NodeExecutionEnv; reader operation/Result/bytes/FileInfo/Error DTOs, literal argv, settled stdout/stderr, exists result and cleanup |

H1 deliberately adapts two upstream tests: the echo tool round and explicit
null-details precedence. It acknowledges `details({old:1})`, then returns echo
output with own `details: null`. API, tool call ID and semantic timestamps are
scripted; faux prompt/cache usage is measured, including all nonzero counters
and costs. C1 runs the source scenario's self reset, assistant, summary pointing
at that assistant, then tail. Marker identity and head target remain distinct;
selected order `[summary, after, tail]` is not numeric-ID order. No Vitest suite,
private user data or real provider transcript is imported.

New observation values encode **every** ordinary object as
`{"type":"object","entries":[[key, encodedValue], ...]}`, every array as
`{"type":"array","items":[...]}`, and own undefined as
`{"type":"undefined"}`. Null and finite scalar JSON stay scalar. Thus a literal
payload object shaped like a codec marker cannot impersonate undefined.
Absent keys, own undefined and null differ. Sparse arrays are rejected, including
nested holes and inherited array indices; a missing own element cannot become
null or own undefined during serialization. Duplicate object entries/JSON keys,
invalid tags, nonfinite values, invalid Unicode scalar strings and unsafe
integers (including integral floats/e-notation) reject. Object-key order alone
is immaterial; true array order, boolean versus number and all payload fields
remain significant. Integral finite `1.0` and `1` share numeric representation.

## Bounded projection with raw evidence

Expected fixtures are actual **raw** synthetic reference observations, not
handwritten output predictions. Python is the single projection owner for both
expected and actual. It returns a projected trace plus a pointer witness; the
raw trace is never mutated. Witness paths use JSON Pointer relative to the
decoded observation, with rule, original and projected values. Recompute these
from raw traces; supplied projection/witness files alone are not attestation.

Projection is limited to these typed fields:

- One global durable ID domain across entries, tasks and submission; root
  conversation stays reserved `1`. Entry anchors derive from full history's
  kinds/message roles and causal occurrence, tool-call versus answer; tasks
  anchor to their terminal entry, submissions to the input. Entry
  `id/conversationId/head/byTaskId/edits[].target`, submission
  `id/conversationId/entry/answer`, task `id/conversationId/owner`, model-tool
  input `assistant`, terminal result `entryId`, C1 requested cutoff and copies
  in ContextView head/entries use the same reversible mapping. Unknown or
  colliding identities reject. Selected context never invents its own anchors.
- ProviderDoc `sessionId` and the two selected request `sessionId` observations
  share a separate bijection. Reusing or changing an identity preserves that
  correlation; it cannot collapse every request into the same constant.
- Only H1 and H2 `toolResult.durationMs` in history and captured provider messages may
  map finite nonnegative integer milliseconds to an elapsed-ms marker. It is
  measured by upstream `performance.now()`, separately from Harness.now. Copies
  must agree with the same history tool-call origin to project; a discrepant
  copy remains numeric and is detected. Raw values and witness retain actual
  durations. Field absence/type/unit remain significant.

Semantic clocks are explicit, including historical faux timestamps;
there is no timestamp rebasing or global clock/performance patch. Task
started/ended times remain visible. Fixed tool-call IDs, arbitrary data fields
named `id/timestamp/durationMs`, text/whitespace, errors, diagnostics, args,
usage/cache/cost, call counts, histories and causal array order are preserved.
Projected evidence additionally records adjacent numeric ID-order relations
only for actual oldest-first history scans and ascending task scans, including
H2 persistence-phase scans. Upstream spec §1's entry ordering and the storage scan/mintId contract
make these relations meaningful. A bijective old/reset ID swap must differ
rather than disappear. This derives comparison facts without sorting any rows
or imposing a total order across independent record allocations.

The selected acknowledged boundaries do not claim full scheduler/stream or
coalesced progress-publication equivalence. No sorting/drop rule masks events.

Schema checks representation, not golden behavior: an absent tool-result
`details` or coherent earlier context is valid input to comparison. Tests
actually remove the observed own null-details field and substitute C1's prior
context while keeping final raw history/cutoff. Both validate and exit **1**;
malformed evidence exits **2**. H2's duplicate-effect mutant inserts an additional
correlated execute fact after reopen and increments the unsafe effect count;
H3's post-abort mutant makes the late commit fulfilled, sets callback-entered
and appends a correlated forbidden entry. Both remain schema-valid and exit
**1**. Schema does not enforce correct safety counts, refusal or final outcome.
An explicitly present task outcome must be an object; null/list/scalar outcomes
are invalid evidence2, while an absent nonterminal outcome and valid object
outcomes remain comparable.

## H2 persistence and controlled fixture clock

Each safety variant owns one real Node SQLite file, models/faux/registry and
execute counter across close/reopen. Stored/current policies are unsafe/unsafe,
safe/safe, safe/unsafe and unsafe/safe. The first invocation writes output and
awaits durable details acknowledgement before signaling started and blocking on
its actual abort signal. Cooperative close joins it. Reopen uses the same DB;
task/history/live/provider snapshots are captured **before** explicit resume.
Close itself changes running tasks to pending; this is not a crash/restart claim.
Safe/safe actually executes twice and succeeds; the other three execute once
and retain the interrupted partial output/details. The model continues to done.
No counter, provider cache or response script is reset between connections.

A constant Harness clock proved insufficient for the two progress marks:
`harness/tool.ts` calls `Progress.markAndWait`; `chord/src/output.ts:374–403`
compares the clock against a future throttle deadline. The original reference
chat helper uses Date.now. The bounded fixture adapts `harness-sleep.test.ts`'s
controlled clock/fakeTimers through actual Harness `now`/`setTimer` hooks.
Only an actually requested foreground timer queues an asynchronous callback;
it advances the historical clock to at least the requested rounded-up deadline.
Cancellation suppresses a pending callback. Background timers are explicitly
declined, as in that source helper, rather than advancing cache-expiry time.
Every arm/delay/advance/cancel/callback/background-decline fact is retained raw
and compared; semantic entry/task timestamps remain significant. There is no
global clock patch, sleep, larger timeout, generic scheduler or timer-fact
normalization. This fixture does not claim arbitrary concurrent timer ordering
or product scheduling/performance parity.

H2 uses one durable-ID mapping per independent DB, anchored from final complete
history/tasks/admission and reused across both earlier persistence snapshots.
Typed task checkpoint assistant/tools, waiting-on task IDs, live run inputs/tool
slots and invocation references join that domain. Provider copies remain linked
across reopen. No checkpoint, policy, memo, restart, effect or timer fact is
rewritten to match an expected outcome.

## H3 abort and E1 DTO boundaries

The H3 run deliberately continues after its abort signal. A synchronous host
commit observer captures immutable marked-task publications without Session
calls. It records the asynchronous cancellation continuation, not physical
signal dispatch: Session internal listeners precede host listeners. abortTask
commits and joins the run; a fresh runtime then handles abort. The existing memo
can be read, both late writes reject before the forbidden-entry callback enters,
and the abort handler commits the actual aborted/mark outcome. Only the exact
registered `Task <subject-id> has a durable abort mark` error template receives
the subject's bijective representation; altered text remains significant.
Commit sequences, memo values, event order and all operation statuses remain raw.

E1 selects exported `createEnvConformance` cases by exact unique names, with a
fresh empty private cwd and one actual NodeExecutionEnv callback each. Wrappers
retain real operation results and delegate with correct `this`. The opened
reader is represented by an explicit scoped handle; class internals are not a
portable trace contract. Uint8Array results become byte-number arrays; Error
instances become explicit name/message/own-field/cause DTOs. Own undefined
Result values and Error paths survive. Reader.close and env.cleanup return void.
The source invalid-range and already-aborted calls are actual captured calls.

Only E1 scenario cwd, typed FileInfo.path/FileError.path within that same
controlled root and FileInfo.mtimeMs receive the new versioned projection.
Root-relative filenames and path equality remain visible, traversal/escape
rejects, fractional finite mtime milliseconds stay raw with pointer witnesses.
Arbitrary path/time text and error messages are untouched. Literal argv executes
the source hostile string without shell interpolation; settled ordered text is
captured separately per stdout/stderr. OS chunk partition/interleaving is retained
privately in versioned `raw-chunks.json`, outside this settled-output comparison
surface. That sidecar explicitly contains both selected scenarios, including an
empty reader chunk list; the runner validates text/stream labels and concatenates
each stream against the corresponding actual raw settled observation.
All readers close and the real env cleanup is awaited. This is bounded POSIX
byte-reader/argv evidence, not watch/Windows/full environment conformance.

## Evidence, licensing and remaining gates

Each successful run retains root `run.json`, exact archive, source and
post-install dependency inventories, locked dependency evidence and complete
per-command stdout/stderr/deadline/exit metadata. Each case directory retains
copied input, raw `trace.json`, `resolutions.json`, actual/expected projections
and pointer witnesses, and `result.json` with input/fixture/module hashes.
H2 also retains its closed SQLite files plus `database-evidence.json` with real
paths/sizes/content hashes; E1 retains raw stream chunks. The runner requires
exactly four unique policy DB records with closed=true and exact private paths,
opens only regular nonsymlink files, and verifies recorded size/SHA against
actually read bytes. It explicitly attests the database SHA map in result.json.
Known auxiliary JSON sidecars are validated and hash-bound in each case result. These raw files are
private evidence, not portable golden expectations. Complete success requires
all registered IDs, all four H2 variants and both E1 scenarios.

The fixture manifest pins actual source/test identities. H1 adapts
`packages/durable/test/harness-tools.test.ts`'s named tool-round and
explicit-null-details tests; C1 adapts `harness-context.test.ts`'s newest/self
head test. H2 adapts the unsafe-intent and replay-policy matrix in
`harness-tools-recovery.test.ts`; H3 adapts the durable-mark test in
`harness-tasks.test.ts`; E1 executes the named exported cases in
`src/testing/env-conformance.ts`. Barrier/clock helpers identify their
`task-support.ts`/`harness-sleep.test.ts` origins and hashes. Reference code is MIT,
**Copyright (c) 2025 Mario Zechner**; its complete notice remains in
`tests/fixtures/durable/UPSTREAM-LICENSE.txt`, with attribution in adapted files.
Scenario inputs are scripted synthetic data. Expected fixtures retain actual
raw runtime observations, including controlled scratch paths, filesystem mtimes
and provider UUIDs. Only the explicitly declared typed fields are projected,
with raw values and pointer witnesses retained; raw observations are not removed
or rewritten. Private command logs stay outside version control.

[Delivery index](specs/2026-10-19-durable-execution-plan.md#5-delivery-order-and-reviewable-slices):
b1 and b2 landed with independent CLEAN and audited pushed CI. Historical ISSUES
and fixes remain in the evidence ledger. b3a adds the local acceptance below;
b3b retains mandatory pinned real CI, selective synthetic artifacts and actual
pushed-job success. b3b landed at `13d061d2` with actual Opus5.5 HIGH CLEAN,
[CI39370449156](https://github.com/ephes/pipy/actions/runs/39370449156)11/11 and
every uploaded artifact entry audited. DE02a1 landed the bounded value/record/port seam below; DE02a2a landed its
internal table comparison and DE02a2b adds bounded current raw-base documents; every original DE01
requirement remains cumulative. No performance, full env/platform, paid-provider
or Python-native parity result is claimed.

## Fresh local acceptance

```sh
scratch="$(mktemp -d /tmp/pipy-durable-acceptance.XXXXXX)"
uv run python scripts/durable_pi_comparison.py acceptance \
  --pi-source /Users/jochen/src/pi-mono --output "$scratch/acceptance"
uv run pytest tests/durable/test_pi_comparison.py \
  tests/durable/test_pi_comparison_cases.py \
  tests/durable/test_pi_comparison_acceptance.py \
  tests/durable/test_pi_comparison_coverage.py -q
node tests/durable/test_reference_codec.mts
```

Acceptance creates an exclusive private root, assigns an execution identity and
bootstraps `reference` exactly once under `reference/`. It accepts no historical
`--reference` bundle or reuse of an existing output. A six-case `reference`0 is
only a six-case result; acceptance0 additionally requires the full H2x4/E1x2
matrix, exported workload checks/readbacks, four fresh valid CLI1 mutants and
complete coverage validation. Prerequisite, malformed, drifted, missing or failed
child evidence returns2; a genuine required reference mismatch returns1. An
oracle's invalid2 or unchanged/no-op0 is a failed acceptance, never a successful
negative. Unit execution doubles/replays are labeled validator/wiring checks,
never fresh reference evidence.

`invocation.json` binds execution ID/root/start and initial manifest identity.
Final `acceptance.json` attests the exact parent reference run SHA/assigned ID,
manifest/coverage/input/verification closure, runtime, workload/hash/module facts,
all four oracles and their full compare command/exit/stdout/stderr artifacts.
Reference archive/source/dependency inventory bytes, copied source/adapters,
physical resolved modules, actual input/raw/projection/witness/result/auxiliary
files and DB byte hashes are rechecked. Start/end manifest and parent byte
identities plus workload/oracle/command artifact hashes must remain unchanged;
revalidating a substituted manifest or internally consistent replacement is not
a freshness proof. Raw evidence is retained. No provenance validator allows a
copied-only old bundle to stand in for the required new bootstrap.

## Exported storage workload baseline

The separate `storage-baseline-v1/workload.json` uses tagged-js-v1 observations,
not the six-case trace schema or a timing golden. It invokes the actual exports
in pinned `src/testing/storage-benchmark.ts`, using actual MemoryStorage and
TIMING_SCALE (1,000 entries,300 tasks,300 family documents). The exported primary
record count is1,870, including auxiliary documents and fork records; it is not
revision/commit/byte count. Twelve unique exported reads use the dataset from the
same live seed and each export's actual expected(dataset). The filtered-task
name contains limit50, while this seed's expected result is5. Entry/address/head
lookups return actual IDs. Replay tails0/16/128/1024, ancient/recent128/256 and
eight-deep fork ancestry are exercised through the exports, not fabricated values.

All12 untimed reads and three fresh untimed write/readback cases pass before any
measurement. Ten measured complete read rounds add120 calls, with each result
checked outside its timed span. Each of the three writers has three measured
samples, each on another fresh seeded/closed MemoryStorage (12 write stores in
all). Real exact entry/task/submission/address/document reads and request-index
lookups verify complete persisted payloads, original baseline preservation,
counts, common commit sequence and mixed record correlations. Return1/100/4 or
an intercepted write list alone is insufficient. Storage closes in finally,
including failure paths; no retained-memory figure is collected.

Raw monotonic start/end spans separate import/process overhead, read seeding,
correctness, each exported run, readbacks and completion. Write timing includes
minting/batch construction and one transparent successful-commit observer append;
seed/readback/assertion costs are outside that run span. The parent separately
records total Node child seconds. This bounded-local-v1 protocol uses no warmups
and differs from both upstream Vitest benchmarks and its ten-total-round memory
study. Hardware reports only OS/release/arch, CPU model/count, total RAM and exact
Node/npm/Python versions, without hostname, username or environment dumps.
Measured durations are finite/nonnegative raw contextual evidence, with no
throughput threshold, timing equality, performance parity or retained-heap claim.

## Exhaustive current and future evidence index

Version2 `tests/fixtures/durable/coverage.json` contains107 explicit rows:
DE00–DE45, P01–P43, DE01a/b1/b2/b3/b3a/b3b, DE02a/a1/a2/a2a/a2b/b,
DE02b1a/b1b/b2/b3 and DE02b2a/b2b. All cumulative
parents remain visible, including the original DE02 acceptance unchanged.
Each row retains original canonical plan text, owner slices and future acceptance.
P source anchors match the exact corresponding plan source cell; DE source anchors
bind the actual slice contract line (or cumulative child range). Bounded current
case/workload/oracle IDs and appropriate existing evidence links are explicit.
Status must agree with the ledger, with cumulative parent status derived from
its children. b3b has empty reference-family own current evidence; its
inherited_reference field separately attributes existing LOCAL b1/b2/b3a facts,
with actual b3b delivery recorded separately from inherited scenario ownership.
Validators reject omitted,
duplicate or unknown IDs, changed ownership/future/source/status contracts and
dangling or unrelated DE evidence links. Malformed plan rows and absent mutation
preconditions fail as explicit invalid evidence2, with no lookup traceback.
Source-only, reference-only, delivery and the narrowly owned DE02a1/a2a/a2b/b1b
bounded-native value/record, internal-table and guard evidence are distinguished; no full native-parity evidence is claimed. Unexecuted future cases cannot enter the executed
registry. Every P row, including P43, remains OPEN. Reference evidence is partial;
DE02–DE45 still owe their concrete Python behavior, native tests, crash/race/wire
and integration acceptance from the unchanged parent plan. DE02a2a owns internal tables/index/Seq/race comparisons; DE02a2b retains raw-base
in the same candidate and cumulative bounded Storage proof. Both have landed, so the
cumulative a2 and a parents are delivered. DE02b is split b1a→b1b→b2→b3: the
landed b1a private guard/lifecycle owner has native tests only (source-only index
evidence); b1b alone owns the bounded-native `session-guard-b1b-v1` case, its
actual pinned Node guard oracle; both have landed. b2 is split b2a→b2b: the
landed b2a private Tx core and raw-base drafts and the landed b2b first internal
Session (line, sync and async commit, publication, close) have native tests only
(source-only index evidence), and the landed b3 alone owns the bounded-native
`session-commit-b3-v1` case, so DE02b and DE02 are delivered. DE03 is split
a→b→c→d before code; DE03a's ownership and connection tests are native only
(source-only index evidence). DE03c1 landed `1563bb68` with table contract
cases, and DE03c2 (landed `a2c4c6d`) extends these native-only tests to raw-base
documents across
Memory/SQLite/reopen, lossless signed zero and numeric versions (D2 (b)/(e)),
retention rows, real write refusals, acknowledgement loss and SIGKILL cuts.
DE03c2 landed `a2c4c6d2`. DE03d is split: d1 adds native Session/SQLite and
bounded workload evidence; d2 retains the actual paired Pi SQLite probes of
D2(a)–(f), two fresh reference chains and the final DE03 gate. No paired SQLite
execution is claimed by d1. No
child alone can complete DE03 or any P row.


## Mandatory reference CI and selective artifacts

The `Durable pinned reference acceptance` job runs on every main push, pull
request and manual CI dispatch, alongside the existing ten jobs. It anonymously
fetches only commit `145f6b3a1f9239e82e587ad60a17290227ae1b55` (the runner's
pin) from `https://github.com/earendil-works/pi.git` into a private new Git
repository and checks tree `c7f3243975e004348e8e9e9fb9fa6f6084110c14`. The official Linux x64
Node26.13.0 archive is checked against SHA256
`d28a96af6c38596f6d9d97c0ee531c13d238d757742387d1928de822d959e997`
(`RUNTIME_ARCHIVE_SHA256` in the reference contract, which the evidence
collector also checks) and the versioned official SHASUMS file; bundled npm
must be11.20.0. No upstream
working tree, credentials, provider or mutable dependency cache participates.
The uploader action's separate Node24 runtime does not select the reference Node.

The private root is declared at the Acquire and Collector step `env` boundaries;
the uploader uses the same controlled path in step `with`. The `runner` context
is deliberately absent from job-level `env`, where Actions does not provide it.
In the job's minimal child environment it runs the permanent codec test and
exactly one fresh acceptance, using the existing CLI:

```sh
node tests/durable/test_reference_codec.mts
python scripts/durable_pi_comparison.py acceptance \
  --pi-source "$DURABLE_CI_ROOT/upstream" --output "$DURABLE_CI_ROOT/acceptance"
```

The job retains full bounded acquisition, runtime, codec and acceptance command
logs. Inner case/workload/oracle/npm deadlines stay unchanged; the outer
acceptance process has a1800-second operational ceiling, with GNU timeout sending
INT followed by KILL after30seconds; the wrapper waits up to1840seconds. Existing
runner process group termination/reaping handles its inner deadlines and
KeyboardInterrupt. The eleven child ceilings total3180seconds; the Acquire
step allows3300seconds including120seconds wrapper overhead. Checkout/setup/
collector/upload each allow300seconds, artifact identity60seconds: all step
ceilings total4560seconds. The5100-second job cap retains540seconds of margin;
job cancellation cannot be assumed to provide the controlled inner deadline.
Host termination or arbitrary
SIGKILL cannot provide a universal no-orphan guarantee. Every required failure
remains a failed job, including acquisition before acceptance creates its root.
No missing prerequisite becomes a skip or a green upload.

The new collector stages only exact registered textual roles:

```sh
python scripts/durable_reference_artifacts.py \
  --acceptance "$DURABLE_CI_ROOT/acceptance" \
  --job-evidence "$DURABLE_CI_ROOT/evidence" --output "$DURABLE_CI_ROOT/staged" \
  --pipy-commit "$GITHUB_SHA" --repository "$GITHUB_REPOSITORY" \
  --run-id "$GITHUB_RUN_ID" --run-attempt "$GITHUB_RUN_ATTEMPT" --job-key "$GITHUB_JOB"
```

Output must be new and outside its inputs. Exit0 means verified textual staging
of the complete original evidence; exit2 means invalid or partial evidence, not
a semantic mismatch. Local mode is explicitly labelled local and cannot attest
a GitHub upload. The wrapper writes schema1 `job.json` containing origin, exact
workflow identity, completed command order, completion and the observed Node
archive size/hash. Each named command has existing runner JSON/stdout/stderr
metadata. Hosted order is source-init/fetch/ref/tree, node-download/shasums/
extract/version, npm-version, codec, acceptance. Local validation records only
actual codec/acceptance commands and no hosted download attestation.

Schema1 `index.json` binds commit/repository/run/attempt/job key, acceptance and
parent execution/manifest identities and every selected source/staged byte size
and SHA256. `GITHUB_JOB` is a key; delivery additionally binds the numeric API
job ID. The index has no self-hash; its uploaded bytes are hashed externally.
Expected golden projection/witness files are independently recomputed before
staging. All actual raw traces, witnesses, versioned E1 chunks, hardware/workload
readbacks, four oracle pairs, H2 sidecar and result DB attestations remain intact.
No ID/time/duration rules are added and no raw bytes are redacted to obtain a pass.

Only exact named text files are eligible, with a32MiB file and256MiB aggregate
limit, strict UTF-8 and no NUL. Reads reject traversal, aliases, symlink leaves or
parents, hardlink aliases, nonregular files, changed identities and changed bytes
before copying. Each directory is pinned with dir_fd/O_NOFOLLOW during opening,
so replacing an intermediate directory cannot redirect a read.
Unknown files are never selected. Invalid evidence preserves only independently
safe registered wrapper logs and a failed/partial index, including missing roles.
Its `missing` roles are fully examined even when another role is unsafe;
`invalid` records unreadable/unsafe role classes without copying their bytes.
Malformed nested helper inventories also produce exit2 and a failed index, with
only the exception class recorded. It never requires an acceptance manifest to
report an earlier failure.

SQLite bytes, `archive.stdout`, `reference.tar` and the Node archive are explicitly
`uploaded:false` with observed size/hash attestations; no DB binary is uploaded.
The two source archives are read under the same alias/identity checks but with
their own 256MiB bound, not the 32MiB upload limit: Pi 1.5.0's archive is about
37MB.
Snapshot, node_modules, Git objects, private home/tmp/cache/npmrc, executables and
unrelated files stay local. This is scripted synthetic input and observed raw
runtime evidence: UUIDs, controlled scratch paths and mtime stay raw. Local
operator paths are not hosted upload evidence. Hosted paths come from controlled
RUNNER_TEMP/workspace; delivery audits actual staged bytes for unintended private
content rather than rewriting them. Upstream MIT provenance is unchanged; the
collector and workflow copy no additional upstream implementation.

An always-run upload selects only the staging directory, rejects missing files,
excludes hidden files and retains artifacts for14days. Artifact ID, URL and
digest are recorded in job logs. Upload success cannot clear an earlier failure.
After authorized push, delivery must download the actual uploaded artifact and
verify its digest, index and every included byte/role plus binary exclusions,
exact commit/run/attempt/API job/artifact identities and all six cases/H2x4/E1x2/
12reads/3writes/four valid CLI1 mutants. Local tests, workflow source and a local
stage do not establish this remote proof. Workflow execution is mandatory; server
branch-protection enforcement is a separate read-only delivery observation, with
no remote settings changes in this slice. That delivery was audited at
`13d061d2`/CI39370449156; it is not native product parity.


The local workflow gate separately executes official pinned actionlint1.7.12
against the complete CI file; optional shellcheck/pyflakes integrations are
disabled for this expression/context check. Permanent host-independent tests
cover the known job-context misuse and compute actual inline child/step/job
budgets. They do not substitute for actionlint or a successful hosted job.
Their YAML parser is an explicit PyYAML dev dependency, locked without changes
to any package version/artifact; ordinary Python tests still require no Node.

## Native value and record boundary — DE02a1

`pipy_harness.native.durable.codec` owns already parsed finite JSON values.
`OwnedJson(value)` validates/copies exact plain containers and scalars into a
private immutable token tree; `thaw()` returns an independent plain tree each
time. `encode_value`/`decode_value` validate a closed schema-version1 tree
envelope. These are value/tree APIs, not public JSON text parsers. There is no
arbitrary nesting256 cutoff; finite1500-level copies are tested. Ancestor cycles,
nonplain/coercing containers, nonstring keys and nonfinite values reject without
calling subclass hooks. Repeated acyclic aliases become independent copies.
Equality and hashing of OwnedJson and its record/query/write/document DTO owners
are explicitly representation-exact: float binary64 bits distinguish signed zero,
and Python int versus float, stored object-member order and Python string
spellings remain distinct. This is ordered owned-tree equality, not JSON-semantic
equality or the JS verification transport. Equal owners have equal hashes;
unequal representations remain separate set/dict keys. DE02a2 index lookup still
requires JS UTF-16 identity independently of this representation equality.
All finite binary64 payloads are supported: subnormals, large integral values,
negative zero and lone-surrogate strings/keys survive. Exact Python ints must be
exactly representable as finite binary64; bool remains distinct. IDs/Seq are
separate exact positive safe integers; cursor positions are signed safe integers.
No DE01 TraceSafeNumber/UTF-8-scalar restriction is imposed on product values.
A parsed Python dict containing both an astral key and its literal surrogate-pair
spelling has two members but only one JS UTF-16 property identity. That dict is
unrepresentable and rejects without silently merging/dropping values. Each
individual spelling/string/key is preserved; there is no NFC normalization,
replacement or lone-surrogate ban. This is not duplicate JSON-text rejection.
The Node key-recipe observation truthfully shows one property with last value2,
not Node rejection. DE02a2 must use UTF-16 identity for request/kind/document
indices, independently of raw Python DTO spellings.

`records` supplies owned ConversationRecord, EntryRecord, TaskRecord,
SubmissionRecord, DocumentRecord and DocumentCreate, with version1
`encode_record`/`decode_record` envelopes. All declared fields and variant
presence are retained. `to_tree()` returns detached values; constructors reject
malformed/unknown fields and versions. `OMITTED` is removed only from selected
optional top-level record fields, never from generic payloads or arrays. None is
JSON null. This omission option belongs to constructors only: decode_record first
owns a strict JSON tree, so decoded OMITTED rejects instead of disappearing.
Record admission checks every top-level key's exact string type before
omission membership or copying. Both versioned decoders check envelope keys
before shape/set membership. These boundaries reject subclass keys without
hash, equality or representation hooks; Storage DTOs take ownership before shape
validation. Model-message fields remain full finite JSON here; canonical rich
message codec fields now have the additive DE06a codec; actual task checkpoint
integration remains DE06b and cumulative DE06 acceptance is still incomplete.
Diagnostics/reprs do not print payloads.

```python
from pipy_harness.native.durable.codec import OwnedJson, decode_value, encode_value
from pipy_harness.native.durable.records import EntryRecord, decode_record, encode_record

value = OwnedJson({"large": 2**60, "zero": -0.0, "items": [None]})
assert decode_value(encode_value(value)).thaw()["items"] == [None]
entry = EntryRecord({"id": 2, "conversationId": 1, "kind": "example", "data": None})
assert decode_record(encode_record(entry)).to_tree()["data"] is None
```

`storage` defines the synchronous Storage Protocol and owned query/address,
StorageWrite, Cursor, Page, EntryLookup and StoredDocument DTOs. Its full method
surface retains later document/history/copy roles. A DTO accepting a delta/copy
shape is not backend support. **A1 has no Python MemoryStorage or Session**.
DE02a2 must implement atomic detached Memory, global root1/mint2/seq1 domains,
ancestry/cursors/indices, concurrency barriers and the current raw-base seam;
unsupported commands reject complete batches. DE02b retains all callback,
revocation, cancellation, guard, acknowledgement-loss, adoption/publication and
close semantics. Existing product sessions/storage/defaults are unchanged.

### Bounded actual Pi versus Python comparison

The separate `storage-records-v1.manifest.json` closes native modules, tests,
script, input, caller adapter, pinned source hashes and the unchanged-form
six-family manifest identity. It adds no ninth adapter to that registry and
changes none of the six golden fixtures. Its phase is `values-records-a1`, not
storage conformance. Source-authored synthetic inputs exercise16 distinct values and31
record variants. The actual Node driver executes Chord `copyJson`/`isJsonValue`,
then Node MemoryStorage.commit/exact-reads as a record producer. Python executes
its real ownership codec and record encode/decode against those observed fields.
Node Storage is reference production only; erased TS record types are not runtime
constructors/validators and no Pi-invalid-record refusal is claimed.

Create a NEW complete baseline acceptance for each fresh paired proof:

```sh
scratch="$(mktemp -d /tmp/pipy-durable-values.XXXXXX)"
uv run python scripts/durable_pi_comparison.py acceptance \
  --pi-source /Users/jochen/src/pi-mono --output "$scratch/acceptance"
uv run python scripts/durable_storage_comparison.py run \
  --acceptance "$scratch/acceptance" --output "$scratch/values-records"
```

`run` requires the ORIGINAL complete acceptance/archive/snapshot/closed DBs,
re-attests its source/dependencies/case/workload/mutant hashes before and after,
checks the actual Node/npm pins again, and executes one separately hashed
caller artifact inside that private snapshot. It does not bootstrap by itself
or re-label a historical/copy-only bundle as fresh: `fresh_reference_bootstrap`
is false and the parent execution/hash is explicit. Two independent newly
bootstrapped parents are required for delivery; replay remains replay.

The verification-only scalar transport encodes numbers as exact binary64 bytes,
strings/keys as UTF-16 code units and objects as sorted encoded-key pairs;
arrays, fields, presence and values remain intact. This is neither the product
codec nor Chord wire encoding. UTF-16 transport joins a valid surrogate pair to
the astral Python spelling; it cannot separately test the literal-pair Python
spelling. Those individual Python spelling roundtrips are native unit tests;
the actual Pi observation tests the shared JS code-unit identity. One redundant
transport sample was removed rather than claiming two distinct JS values.
Raw observed/native/roundtrip trees, resolution provenance,
Node-only commit context and actual ownership facts remain available. The alias
negative changes the recorded independence witness, since JSON cannot carry a
live alias graph. Four freshly derived valid field/ID/signed-zero/alias-witness
mutants each require public comparison exit1, with independent positive exit0;
invalid input is2 and cannot count as mismatch. The standalone command is:

```sh
uv run python scripts/durable_storage_comparison.py compare \
  "$scratch/values-records/observed.json" "$scratch/values-records/native.json"
```

The same exit classification applies to `run`. After validating both outputs,
Pi/native or Pi-consumed DTO roundtrip divergence writes result status `mismatch`
and returns1. Its `mismatch-report.json` binds observed/native/roundtrip file
names and SHA256 values, with independent equality flags for both comparisons.
Invalid evidence or failed provenance remains2 and cannot produce a successful
or semantic-mismatch result. A successful run retains `roundtrip.json` too.

These local proofs do not extend hosted CI/collector roles. Ordinary pytest
remains host-Node/network-independent. The existing hosted six-family gate and
permanent `node tests/durable/test_reference_codec.mts` remain unchanged.
Adapted record/storage/driver shapes retain MIT Copyright(c)2025 Mario Zechner;
full notice remains in `tests/fixtures/durable/UPSTREAM-LICENSE.txt`. Exact
reference identities and source hashes live in both closed manifests.


## Internal table comparison (DE02a2a)

The delivered `memory-tables-a2a-v1` phase at `85390e2b` was an internal
**table-only** comparison:17 actual exported Node cases/255 calls, seven paired
recipes/70 operations and seven valid mutants. It explicitly refused documents.
Its actual Opus5.5 HIGH CLEAN and [CI39408774643](https://github.com/ephes/pipy/actions/runs/39408774643)
success11/11 were independently audited. Historical ISSUES, accepted raw-limit/
navigation repairs and the declined performance suggestion remain in the ledger.
Those old private manifests/bundles retain their table-only meaning. The current
CLI advances to the cumulative a2b phase below; it accepts no old-phase shim.

## Current raw-base storage comparison (DE02a2b)

`memory-current-base-a2b-v1` executes real pinned Node MemoryStorage and real
internal Python tables/current raw-base documents, with no product/factory/SDK
integration or full Storage/Session parity claim. Create, base change/version
transition, retire, current materialization, exact-address find and exact-scope
scan all use the **same private candidate/authority and one adoption** as tables
(the A2b implementation; since [DE-memidx](specs/2026-12-09-durable-memidx.md)
Memory applies a batch to its state in place and a journal undoes a refused
one). At the A2b delivery, delta/copy/numeric historical/fork materialization rejected
whole requests/batches; A2b landed at `72253352`, completing a2/a while Session
DE02b and DE03 were then gated. This comparison retains that raw-base measured
lane. Current backends additionally accept [supplied current deltas and semantic
schema2](durable-current-deltas.md) through independent S (DE04b1b2); copy and
numeric history landed with DE27a ([document history](durable-document-history.md)),
forks remain DE27 and the actual Draft/Tx/checkpoint join remains J.
All43 P remain OPEN. Original six DE01 fixtures, eight-adapter closure,
hosted CI/collector and permanent Node codec remain unchanged; this local
comparison is separate from that hosted job.

```sh
# Fresh private owner-only root; normal caller HOME, isolated child state.
scratch="$(mktemp -d /tmp/pipy-durable-tables.XXXXXX)"
uv run python scripts/durable_pi_comparison.py acceptance \
  --pi-source /Users/jochen/src/pi-mono --output "$scratch/parent"
uv run python scripts/durable_storage_comparison.py run \
  --acceptance "$scratch/parent" --output "$scratch/a1"
uv run python scripts/durable_memory_comparison.py run \
  --acceptance "$scratch/parent" --output "$scratch/tables"
uv run python scripts/durable_memory_comparison.py compare \
  "$scratch/tables/observed.json" "$scratch/tables/native.json"
```

Each run needs a new output and absent caller destination in the private snapshot.
`run` executes the real driver; it honestly records `fresh_reference_bootstrap:false`
and binds the complete original parent acceptance execution/hash. Two new parent
bootstraps with their own a1/table executions form final local evidence. Copying
or replaying an old bundle is not a fresh execution. Exact archive, original
lock/dependency/source/module hashes and Node26.13.0/npm11.20.0 are verified using
the existing fail-closed bootstrap; no upstream writes/providers/user data occur.
`storage-memory-v1.manifest.json` closes the native implementation, two test
files, caller, input and all a1 helper artifacts, plus exact five pinned source
hashes. The original delivery closed16 paths; the current17-path closure also
binds the decoded applier now imported by Memory. Hash direction is
code/tests/coverage → baseline manifest
→ a1 manifest → table manifest; no manifest hashes itself. Start/end manifest
and original parent byte identities are checked. The child deadline is60s and
process-group cleanup is inherited from the bootstrap; no missing prerequisite
or runtime failure becomes a skip.

Twenty-one **actual exported Node** `createStorageConformance` cases are selected
by their exact source names in the input; each uses fresh real MemoryStorage,
exactly-once callback and finally-close. `reference-context.json` records these
identities/counts; `conformance-raw.json` retains all326 ordered calls, full typed
arguments/results, error names/messages/stacks/causes. These Node assertions
alone are not Python conformance. Eleven **derived paired recipes** separately
exercise both actual implementations: identity/highwater/Seq/empty/exhaustion,
replacement/status/request-index, ancestry/markers/owners, cursors, UTF-16 keys,
live ownership observations, ID exhaustion and current documents/mixed rollback.
They contain128 ordered
operations; the arrays and all outcomes are preserved. Indexed-string recipes
retain their table-only derived labels. The full exported indexed-string case
also runs in Node, but none of the exported Node assertions alone claims Python
suite completeness. Added Node lifecycle/address/rollback cases can use deferred
history/delta APIs; paired Python recipes execute only the declared supported seam. Missing/null/undefined and
all record fields remain distinguishable. Source-order request winners have no
fallback after removal, and legacy cursors without order use the table default,
rejecting an opposite explicit query order.

Raw Memory accepts a dangling parent without Session graph validation. Descending
entry iteration is lazy: a page reads only its `limit+1` lookahead, a scoped point
lookup stops at its first match, and a head lookup returns a local marker before
unneeded ancestor access. Both scan orders stop when the accumulated parent cap
falls below the query minimum. Ascending deliberately builds the capped segment
list before yielding entries. The paired recipe pins these cuts with accepted
raw records; native controls also retain the required parent access when an
ascending scan or page lookahead really needs it. No new graph validation or
exception normalization is introduced.

The dedicated transport preserves finite binary64 bits and UTF-16 code units;
object members are sorted by their encoded UTF-16 keys for cross-language
verification only. IDs/Seq and cursor after positions are typed roles. Negative
integral Number cursor positions are converted to exact Python integers only at
that cursor boundary; payload numbers and signed zero are untouched. Raw backend
labels are retained; comparison projects only `backend` to `storage` and Python
`RuntimeError`/`StorageClosedError` names to Node `Error`. Error messages and
StorageRequestError, call order, IDs, commit sequences, records and cursors are
not normalized. This is separate from representation-exact OwnedJson equality.

`native-context.json` records five independently constructed literal Python
surrogate-pair spellings; UTF-16 transport by itself cannot prove those Python
spellings. Native tests additionally prove actual retained-input/read/page/old-
snapshot isolation and placement independence, with real contended write/write,
write/read, write/mint and write/close barriers on the common authority. The
scripted ownership recipe records its actual commit/read/mutate/reread calls and
facts; serialized facts do not replace these live tests.

For both public `run` and `compare`,0 means bounded equality,1 means a schema-valid
semantic mismatch,2 means invalid evidence/prerequisite. Recorded argument packs
are validated by the same per-operation shape/DTO guard as recipe arguments,
including write/query/ID/cursor fields and zero-argument roles. They are not
required to equal scripted values: valid wrong arguments remain semantic1;
null packs or malformed fields are invalid2. The18-role guard includes all current
methods plus live ownership operations;128 recorded operations cover17 roles.
Exact submission has a direct helper guard, not a fabricated paired CLI claim. A mismatch run emits
`result.json` plus `mismatch-report.json` binding raw and projected hashes; its raw
expected/actual files can be passed back to `compare`. Invalid runs emit no
successful result or semantic mismatch report. Fourteen freshly derived valid
field/ID/Seq/request/status/document-address/scope/cursor/alias mutations require a
separate positive CLI0 and negative CLI1; CLI2 is refused as a mutation pass.
These are local table-oracle mutations, not the four DE01 semantic mutants.

Product code imports no verification tool or fixture. Table/scan code and selected
source-derived cases retain MIT Copyright(c)2025 Mario Zechner; exact sources are
pinned in the new manifest, and the full [upstream notice](https://github.com/ephes/pipy/blob/main/tests/fixtures/durable/UPSTREAM-LICENSE.txt)
is preserved. [The delivery ledger](specs/2026-10-19-durable-execution-evidence.md#de02a2a-local-table-evidence)
records historical table checks and delivery. The [a2b admission](specs/2026-10-19-durable-execution-evidence.md#de02a2a-delivery-and-de02a2b-admission)
and [a2b delivery](specs/2026-10-19-durable-execution-evidence.md#de02a2b-delivery-and-de02b-split)
record the a2b gates and the DE02b split; no CI result is claimed for a2b.


## Observed raw table page-limit boundary

For the exact pinned `MemoryStorage` source (`memory.ts:203–210`, table loops
`447–462`, `547–566`, `575–592`, entry loop `515–538`), the observed integer limits
**0, -1, -2 and +1** have the following boundary in all four table scans:

| Observed limit | Empty table or filtered nonmatching records | Matching records |
| --- | --- | --- |
|0 | Empty page, no next cursor | Raw failure |
|-1 or -2 | Raw failure | Raw failure |
|+1 | Empty page, no next cursor | One full record and the expected ordered cursor when a second record exists |

Actual pinned Node v26.12.0 throws `TypeError` with message
`Cannot read properties of undefined (reading 'id')` for those failure rows.
Current native Python throws `IndexError` with message `tuple index out of range`.
The page builder slices first and then accesses the last item when constructing
`next`; the underlying scans do not impose a positivity check. In particular,
negative-limit empty pages do **not** behave like limit0 empty pages. The permanent
48-case native matrix covers four scans × empty/nonempty/filtered-nomatch × these
four explicit limits, exact full pages/cursors and the raw Python exception.
This empirical domain is not an untested rule for every nonpositive value.

The independent actual Node/Python48-row probe retains both raw exception
classes/messages/stacks and exact nine source-module hashes. It reads an
identified pinned snapshot with new Memory instances and is explicitly not
another bootstrap or full-reference acceptance. No Node dependency is introduced
into ordinary pytest. No error-class equality or full native error parity is
claimed; errors are not projected to force this boundary into the70-operation
paired trace. Existing paired cases and their explicit language projection remain
unchanged. A new positivity guard would change the actual limit0 no-match result,
so this raw backend boundary is deliberately preserved. Session admission and
product integration remain later work; every P row stays OPEN.


## Raw-base grouping and ownership contract

Document actions are grouped per ID against the pre-batch state: at most one
create/base-content command and one retire. Create+retire and live base-change+
retire work in either command order. Duplicate content/retire, unknown/retired IDs
and global ID reuse fail. New empty lifetimes stamp createdAt==retiredAt and keep
the ID consumed. Final live address cardinality is checked only after every
table/document change of the batch and its owner/status/request/entry/address/scope
index changes exist. A supported late address conflict and an allocation fault both
leave the old authority/counters unchanged; unsupported delta/copy preflight is
not used as a substitute for this proof. No fallible document application occurs
after table publication. Until [DE-memidx](specs/2026-12-09-durable-memidx.md)
this was a deliberately complete candidate without a performance claim; since
then a batch changes the state and Pi's sorted indexes in place and a journal
undoes a refused or interrupted batch, so the same checks restore the old state
by undo (JSONL still prepares on a detached copy of its published state).

An address distinguishes session/conversation/task scope, kind and singleton
versus explicit family key (including empty key). UTF-16 identity applies to kind
and key, preserving distinct lone surrogates; representation-exact OwnedJson
identity remains separate. Retire-old/create-new at one address works in either
order. A create+retire at an occupied address has net-zero cardinality; conditional
pointer removal preserves the existing current incarnation. `document(id)` never
follows an address replacement; `find_document(address)` does. A base replaces
the entire object/version; retained policy fields remain exact and current
materialization has deltasSinceBase0. Returning them does not implement history.

Document cursors deliberately ignore `order`, resume after the signed-safe ID
ascending and emit ascending next cursors. They do not use table `scanStart`.
Actual pinned Node/native12-row document limit observation (empty/nonempty/
filtered-no-match ×0/-1/-2/+1) retains the same source page-builder cuts described
above:0 without matches empty;0 matching and -1/-2 fail; +1 exact pages/cursors.
Raw Node TypeError and native IndexError remain distinct. This separate probe
uses an identified snapshot and claims neither another bootstrap nor paired
error-class equality. No positivity policy or error normalizer is introduced.

Ordinary host-independent tests cover all Protocol methods/closed refusal, live
input/read/page/old-snapshot/placement ownership, late mixed rollback/allocation,
UTF-16 indices and witnessed mixed write/write, write/read, write/mint, write/close
and failed-writer/waiter settlement on one actual authority. Private guard mutants
remove final cardinality, conditional pointer removal, ascending document cursor,
scope-kind and UTF-16 identity; the permanent tests reject each. Actual exported
Node cases, paired operations, CLI mutants, raw-limit probes and live native
concurrency tests are distinct evidence, never clones or replacements.


## Python point admission boundary

Public document/read/find/scan ingress requires exact built-in types before any
comparison/coercion/hash/repr of caller data. Only exact `current` or positive-safe
integer Seq is a Point; a2b numeric history remains unsupported. Foreign Python
objects and subclasses cannot execute hooks under the Storage authority. Query
DTO ownership rejects foreign values before point validation; close refusal
remains under the same non-reentrant authority. This input-safety boundary does
not restrict raw content.version: raw0/-1/1.5 retain their actual Memory meaning,
separate from later defineDoc's positive-safe definition policy.


## Session guard comparison (DE02b1b)

`session-guard-b1b-v1` compares the **guard and lifecycle owner only**: pinned Pi
`SessionImpl`'s protected guarded Storage against the private native b1a
`SessionLifecycle`/`GuardedStorage`, each over a fresh real Memory backend per
scenario. There is no Session line, Tx, product, factory or full Session parity
claim, and all43 P rows remain OPEN.

```sh
# Same fresh parent as the a1/a2b children above; a new output each time.
uv run python scripts/durable_session_guard_comparison.py run \
  --acceptance "$scratch/parent" --output "$scratch/guard"
uv run python scripts/durable_session_guard_comparison.py compare \
  "$scratch/guard/observed.json" "$scratch/guard/native.json"
```

**Node oracle.** The package entry exports only `createSession`, so the driver
`scripts/durable_reference/cases/session-guard.mts` imports `SessionImpl` from
`packages/durable/src/session/session.ts` in the pinned snapshot. A bounded
subclass adds only a `guarded` getter over the protected `storage` (the
module-private `GuardedStorage`) and records `report`; `beforeClose`,
`assertUsable` and `conversationCreated` stay inherited. `reference-context.json`
records the base class, the exact own members and that `guarded` is a
`GuardedStorage` distinct from the backend. Closing goes only through
`SessionImpl.close`: Pi's `GuardedStorage.close` is not close-once, so the
native facade's close-once `close()` is the owner's role, not a Pi guard claim.
A controlled backend wraps real `MemoryStorage` and scripts per-handle holds and
outcomes (pass, throw, abort-then-throw as in Pi test 410, synchronous throw)
plus a held or throwing backend close (after the real close, as in Pi test 192).
Guarded calls start synchronously, so the backend reads the caller's handle; the
native side uses a thread-local handle.

**Recipes and trace.** `tests/fixtures/durable/session-guard-v1.input.json` is a
closed recipe of27 scenarios/307 steps: all16 delegates pass through; 14 read
variants (13 roles plus the scoped `entry` form) under request error, cancelled
error and cancelled success stay healthy; commit and mint are never exempt
(request error or a cancelled facade); ordinary errors are fatal on mint and on
3 of 13 sampled read roles (b1a's native suite covers all13); Pi
harness-storage-failure tests 121/132/156/192/267/276/291/301/358/410 (release
1.4.0 lines) anchor the
late-read, paged-drain, close-failure, first-cause, invalid-request, reentrant
report and cancelled-read cases; concurrent and cancelled closers, a direct
`fail`, health-before-seal admission, a synchronous throw and a refused commit
proven unapplied by an unguarded backend read complete the set. Both sides emit
one trace shape: per-step outcomes, an ordered effect log (backend call/return,
report with `failure_visible`, close enter/exit) and the terminal end. Errors
project to a closed kind set by strict predicates (scripted identity,
`SessionFailed` with cause, the plain closed `Error`, the closer's abort reason,
real `StorageRequestError`, otherwise unclassified); no class-name map is used.
Caller settlements are recorded per step, never interleaved into effects.

**Bounds.** Pi seals the guard in a line job some microtasks after
`session.close()`; b1a seals inside `close()`. Recipes never admit a guarded call
between a close start and a `quiesce` barrier (Node: one `setImmediate` drain;
native: the closer finished or is blocked behind a held backend call), and the
validator enforces this. That window, with a busy Session line, belongs to DE02b2;
DE02b2b implements it natively (guard reads stay admitted until the line drains)
and proves it in native tests only, not in this oracle.
Also not compared: the order of report versus outcome publication for a healthy
close failure (b1a publishes first; Pi reports first), Python-only
`BaseException` handling, non-Error JS throw values, Harness `safeReport` and
close listeners. b1a's native tests keep the Python-only behavior. Every native
observation follows a join, an Event or a held blocker; threads are named,
non-daemon and reaped, and an unreaped thread is invalid evidence. `run` executes
the native recipes in a bounded child process (120s deadline, minimal
environment) that exits without waiting on a stuck worker and whose process group
is killed and reaped at the deadline, so a never-returning worker still ends `run`
with exit2.

**Exit contract.** `run` and `compare` exit0 for bounded equality,1 for a
schema-valid semantic mismatch and2 for invalid evidence or a failed
prerequisite. Only `run` writes artifacts: hash-bound `result.json` (plus
`mismatch-report.json` on1), and nothing of either on2. `compare` returns only
its exit code; it writes no artifact and attests no provenance. A native `unsettled` outcome or end, or a pending handle outside
the declared blockers, is a valid Python mismatch; in a Node trace it is invalid.
Eighteen schema-valid guard mutants (exemption flips, late success or late error
leaking, first-cause replacement, report twice or missing, close before drain,
double close, admission after seal, swallowed or missing close failure, a waiter
cancel undoing close, seal before health, an unguarded synchronous throw, an
admitted reentrant report, a split cause and, since R15-3, a guard that fails the
Session for a commit failure) each need positive0 and negative1. As native
negative controls, b1a's private source mutants run through `native()`: seven
produce mismatch1 (since R15-3 no b1b scenario reaches `first-cause-only`), and
the three that only b1a's native race and
`BaseException` scenarios reach (split success/error settle, close error
replacing an in-flight exception) stay equal by design.

**Release 1.5.** Pi's guard leaves a commit's outcome to the Session writer, so
a guard-only commit failure neither fails nor reports the reference Session
(U07, U08), and Pi reports a failed Storage call as `storage_failed` (U34).
Since R15-3 the native guard does the same: `GuardedStorage.commit` refuses a
failed or closed Session before the backend and counts as underway for close,
but returns the backend's result or error unjudged, and the Session writer
fails the Session (see [batch commit](#batch-storage-commit-r15-3)). A Session
that a guard-only commit failure leaves open ends `open` on both sides; the
native driver records it at once, because nothing is pending, where the Node
driver waits two seconds. Both callbacks now expose the same failure kind. The
`reentrant-report` scenario injects a fatal read and witnesses the failure
from inside the callback. All guard scenarios compare directly against Pi. The `commit-exempt` mutant is
withdrawn and `commit-guard-fatal` is its successor. The b1a private mutant
`first-cause-only` no longer shows in this paired recipe, because no b1b
scenario latches a failure after a first one any more; the b1a guard tests
still kill it.

`session-guard-v1.manifest.json` closes the a2b inventory plus `session.py`, its
test file, this script, the driver, the input and the comparison tests, pins six
reference sources and the two upstream test files, and states the scope above.
Hash direction is code/tests/coverage → baseline → a1 → a2b → b1b. The run copies
the driver to `snapshot/session-guard.mts`, checks Node26.13.0/npm11.20.0 and
module and dependency provenance, and records `fresh_reference_bootstrap: false`,
`session_line`, `tx` and `full_session_parity` all false. Adapted upstream test
support keeps MIT Copyright(c)2025 Mario Zechner and the full
[upstream notice](https://github.com/ephes/pipy/blob/main/tests/fixtures/durable/UPSTREAM-LICENSE.txt).
The [b1b admission](specs/2026-10-19-durable-execution-evidence.md#de02b1a-delivery-and-de02b1b-admission)
and [local evidence](specs/2026-10-19-durable-execution-evidence.md#de02b1b-local-guard-oracle-evidence)
record the gates and the two fresh chains.

## Batch Storage commit (R15-3)

The Storage port follows release 1.5.0's `Storage.commit(batches, receive,
context)` in Python spelling: `commit(batches, receive) -> CommitResult`.
`batches` is a non-empty tuple of write tuples. Each batch is one atomic commit
with its own seq, checked against the state the batches before it left. The
first batch that Durable's own checks refuse (global IDs, document actions,
sequence exhaustion) is not stored, nor any batch after it, and
`CommitResult(stored, refused)` reports both. Any other failure raises, and the
outcome is unknown: SQLite runs the whole call in one `BEGIN IMMEDIATE`
transaction and rolls it back, while Memory, which stores each batch at once,
keeps the batches before it, as Pi's Memory does. A check whose database call
failed (Pi's `watchCalls`) or that found damage raises instead of refusing.
`receive(index, seq)` runs once per stored batch, in order, after the batches
are durable and before `commit` returns, outside the backend's lock. A document
copy in any batch refuses the whole call (DE27). Like Pi's backends, Memory and
SQLite store an empty batch as a commit; the Session never sends one.
`commit_writes(storage, writes)` is Pi's `commitWrites()` testing helper: one
batch, its seq or its refusal raised. `mint_id()` returns an ID above every ID
minted since the storage was opened and every stored ID, also across reopen.

The Session sends one batch per call
([deviation D1](specs/2026-11-03-durable-release-1.5-bridge.md#deviation-d1-the-session-line-stays-held-through-storage))
and judges the call as Pi 1.5's writer does. A Session that failed while the
call ran rejects the commit with `SessionFailed` and publishes nothing. A batch
received before its call raised is durable: it is adopted and published, its
waits resolve, and then the Session fails with the call's error, which the
commit raises (U08). Should its adoption or the backend's publication scope
fail as well, the Session still fails with the call's error and the commit
raises its own error, as Pi's writer settles such a part. An own observer's error fails
the Session after the host observers receive the commit. If Storage also
raised after the receipt, the observer error is reported as `listener_error`
and the storage error fails the Session (U16). A refusal, a raise without a receipt, or a result without
the batch's receipt (`RuntimeError("Storage committed without adopting the
batch")`) fails the Session and publishes nothing. A backend may provide the
optional `publishing(publish)` scope; the Session then runs the adoption and
publication inside it and fails if the scope raises or returns without running
them. Memory and SQLite provide none. The ports of the 1.5 conformance batch
cases live in `tests/durable/storage_contract_cases.py`, the SQLite rollback
cases in `tests/durable/test_sqlite_storage.py`, and the writer cases in
`tests/durable/test_session_batch_writer.py`.

## Session commit comparison (DE02b3)

`session-commit-b3-v1` is the cumulative paired acceptance for the first internal
Session: the actual pinned Pi `SessionImpl` against the private native
`session_core.Session` in **both** native modes, sync `commit()` on owned threads
and async `acommit()` on one event loop, each over a fresh real Memory backend
per scenario. It closes the DE02b gate together with the
[guard comparison](#session-guard-comparison-de02b1b) (b1b) and the a1/a2
storage comparisons above; there is no product, factory, typed-document, fork or
full Session parity claim, and all43 P rows remain OPEN.

```sh
# Same fresh parent as the a1/a2b/b1b children above; a new output each time.
uv run python scripts/durable_session_commit_comparison.py run \
  --acceptance "$scratch/parent" --output "$scratch/commit"
uv run python scripts/durable_session_commit_comparison.py compare \
  "$scratch/commit/observed.json" "$scratch/commit/native-sync.json"
```

**Commit observation (Pi 1.5).** Register an object with
`session.observe_commits(observer)`. Its synchronous
`advance(publication, context)` receives the stored changes and the native
commit's cancellation view (`None` when omitted). Session components update
their own state first. The host observers attached at dispatch then receive
the commit in registration order. Scheduler wakes and abort signals follow.
An observer may detach itself or another observer during dispatch.

`observation.detach()` releases the registration without calling `end`.
Otherwise `end(reason)` runs once after the last admitted publication. At
normal close its kind is `failed` with the error message `session closed`.
On Session failure it carries the original error. A thrown exception or
rejected awaitable from `advance` is reported as `listener_error`; an
attached observer is then detached and ended with that error. A late rejection
after detach still reaches the reporter. An end callback may request close; its own rejection is reported once. Native
dispatch keeps the Session line held. Callbacks run on the publishing or closing
thread. Returned Futures keep their owning loop. Coroutines use the registration
loop, or a shared loop for synchronous registrations. The scheduler drains its
private loop at shutdown and cancels outstanding observer tasks on that loop.
A Task already started on that private loop must finish its cancellation cleanup
for the scheduler thread to join. Register from the host event loop to run
asynchronous observer code throughout Session shutdown.

**Publication and end values.** A document update has `kind="change"`,
`record`, `conversation_id`, `version`, `value` and `ops`. A retirement has
`kind="retire"`, `record` and `conversation_id`. The commit trace preserves
both tags. The value returned by `wait_closed()` or `await_closed()` is a
`SessionEnd` with `kind="closed"`, or `kind="failed"` and the original
exception in `error`.

**Node oracle.** `scripts/durable_reference/cases/session-commit.mts` uses the
same bounded `SessionImpl` subclass as b1b (a `guarded` getter for off-line
guard reads and a recording `report`; nothing else is overridden) and closes only
through `SessionImpl.close`. `createTask` receives a structural task-definition
stub. The clock is constant and the document timer is declined, so nothing is
swept or evicted. At DE02b3 delivery the document definitions forced checkpoint
bases. DE04b1b3a removes that adaptation: the current driver uses absent policy
and actual delta changes, retaining complete writes, counts and publication ops.
`reference-context.json` records actual absent policy, zero sweeps and admitted
delta-write counts. Historical full-base delivery evidence keeps its dated scope.

**Recipes and trace.** `tests/fixtures/durable/session-commit-v1.input.json`
holds 41 closed scenarios (405 steps; 35 also run in sync mode): commit and
tables (minted IDs, before/after-acknowledgement cuts, a request error from
commit, IDs never reused, ingress with no alias, read-after-write, final owners),
default-delta documents (create/change/adopt identities, copy per placement, the
empty batch, escaped/returned drafts, callback failure, pending acquisitions, no
late initializer, a captured Tx, memoized duplicates, the old revision during a
held commit, assembly rollback, retire and recreate, a cold load), line and
cancel-view cuts, failure poisoning and late-read discard, publication order and
listener containment, and close drain windows. Callbacks are closed programs
interpreted identically on both sides. Each scenario yields per-step outcomes,
one ordered effect log (backend call and return with arguments and values,
publication with its changes, close listeners, reports, initializers, marks,
caught errors, close enter/exit) and the terminal end. Errors project to a closed
kind set (scripted identity, `SessionFailed` with its cause, the commit's abort
reason, `ReadAfterWrite` with its method, revoked drafts, settled Tx, pending
operations, closed Session, request errors, and plain core errors with
byte-equal messages); anything else is `unclassified` with its producing side and
never compares equal. Publication change order is compared strictly.

**Cell map.** The recipe's closed `cells` map splits every original DE02,
DE02b and retained DE02b2 cell into 22 atoms and names, for each, the paired
scenarios and the native tests (resolved by `ast` against the b1a, b1b, b2a and
b2b suites) that carry it. Adoption failure and reentry are native-only (the
bounded subclass cannot reach the host-built `Transaction.adopt`; Pi hangs on a
line reentry), and the "Kernel/storage spec" atom is this section with the
[harness spec](harness-spec.md).

**Bounds.** Every concurrent fork is joined by a barrier before the next
effect-producing step; after an idle close no guard read runs before a `quiesce`,
while a busy line keeps guard reads admitted until it drains (Pi seals its guard
in the close line job). Native-only, never paired: adoption failure, reentry,
every `Task.cancel` row, Tx/draft affinity, coroutine listeners, bulk
queued-rejection timing, background-close reporter routing, process-control
exceptions, a sync callback returning an awaitable, and a sync commit settling
while its own inline backend close is held (without a loop the failing commit's
thread runs the claimed close before it returns; recipes settle it after the held
close is released). Not exercised: a caller mutating an entry draft's top-level
keys while the append is pending (Pi reads them after its awaits, native at the
call; a nested mutation is captured on both sides and is paired). Not compared
at all: typed documents, migrations, families, task-scope documents and
terminal-task retirement, checkpoint callbacks, forks, `documentState`,
`watchDoc`, retention, `unloadDocuments`, telemetry and listener context, Harness
hooks and SQLite.

**Exit contract and controls.** As for b1b: `run` and `compare` exit0 for equality
(Node against both native modes), 1 for a schema-valid mismatch and2 for invalid
evidence or a failed prerequisite (`compare` of two native traces of different
modes is invalid); only `run` writes `result.json` (plus `mismatch-report.json`
on1). The native recipes run in a bounded child with a 240s deadline. Twenty-eight
schema-valid trace mutants (queued cancel running the callback, cancellation
rolling back a running or admitted commit, FIFO reorder, read-after-write
allowed, unchecked final owners, reused IDs, a late initializer, a live escaped
draft, pending operations committed, the callback error lost, a caught read
committing, a late read leaking, before-ack applied, after-ack adopted,
publication before the commit returns or on failure, internal listener errors
reported only, rejecting the commit or skipping the host, a missing observer end, host listeners skipping the rest, close
before admitted work, admission after close, close listeners after the report,
the guard sealed early) each need, in every `run` and whatever the native
outcome, positive0 (the observed trace against itself) and negative1 (against the
mutant), as in a1/a2b/b1b, so a valid Node/native mismatch still exits1 with
`result.json` and `mismatch-report.json`; the permanent tests also compare each
mutant with every native mode it runs in. Rerun through the native runner, b2b's nineteen source mutants flip the
designed cells (the line hold during drain and the pending check in async mode;
the queued-cancel cut, post-callback health check, internal-versus-host routing,
close predicate and close-listener order in both), leave the Python-only ones
equal and fail closed (exit2) for a close run on the event loop.

**Release 1.5.** `tests/fixtures/durable/session-commit-v1.divergences.json`
declares the 42 scenario/mode pairs with cache-read differences. Both traces record the callback's report kind in the existing
`type` field. See the [dispositions](#release-15-dispositions-r15-1b).

`session-commit-v1.manifest.json` closes the b1b inventory plus `tx.py`,
`session_core.py`, their native test files, this script, the driver, the input
and the comparison tests; it pins twelve reference sources and four upstream test
files and states the scope above. Hash direction is code/tests/coverage →
baseline → a1 → a2b → b1b → b3. The [b3 admission](specs/2026-10-19-durable-execution-evidence.md#de02b2b-delivery-and-de02b3-admission)
and [local evidence](specs/2026-10-19-durable-execution-evidence.md#de02b3-local-session-comparison-evidence)
record the gates and the two fresh chains.

## Additive canonical DTO codec (DE06a)

The private [canonical DTO codec](durable-canonical-codec.md) encodes canonical
messages, frozen requests and provider/tool outcomes without runtime hookup.
DE06a depends on DE02a1 and the existing DTOs; DE06b depends on DE05 and DE06a
and owns actual checkpoint/phase integration. The original DE06 acceptance
remains cumulative. [The backlog](backlog.md#additive-canonical-dto-codec-de06a)
and [evidence ledger](specs/2026-10-19-durable-execution-evidence.md#next-delivery-gate)
own current status and delivery gates.


## Native current-base SQLite workload (DE03d1)

`scripts/durable_sqlite_workload.py run --output NEW_ROOT` creates a new private
artifact root and refuses any existing path. `verify ROOT` validates the closed
input, script/runtime-source identities, artifact hashes, correctness and
budgets. Exit 0 means complete verified native execution, 1 means a well-formed
behavior/budget mismatch, and 2 means invalid/incomplete/drifted evidence. This
is native evidence only; DE03d2 owns comparison against Pi.

The closed input `tests/fixtures/durable/storage-sqlite-workload-v1.input.json`
selects upstream timing scale: 1,000 entries, 300 tasks and 300 current-base
family documents, batched by 100. Three read rounds cover exact entry, first
100 entries and cursor continuation, the five matching filtered tasks, exact
family address and current document contents. All seeded records are read back
exactly, including entry commit sequences and request/document indexes. Three
samples of each upstream write shape (one 128-byte-text entry, 100 entries,
and a mixed entry/task/submission/base-document commit) run cumulatively on
that timing-scale dataset; this deliberately does not reproduce the upstream
write benchmark's separate 100-entry baseline. Each sample records before/after
public-scan counts, IDs, submitted count, actual returned commit sequence and
timing; every resulting record is read back after clean close/reopen. Native
Storage returns a sequence, not a record count. All workload sizes and rounds
come from the loaded closed configuration; a smaller private test configuration
checks that the algorithms consume those values.

One bounded child performs the clean workload; another seeds and announces a
committed WAL before the parent sends real SIGKILL; a third bounded child
recovers and checks the unclean store, including all persisted records and
`integrity_check`. These private child targets never spawn descendants. On
startup/readiness failures and deadlines the parent kills the group while its
leader remains unreaped, then reaps the leader and closes all pipes. Normal
completion performs no later signal or existence probe on a reusable PGID. Recovery/open timing includes unclean-open
validation/quick_check and is reported separately from read timing. Hardware,
Python/SQLite versions, backend/durability, runtime import path, PRAGMAs and
DB/WAL byte sizes remain in the artifacts; WAL is measured before clean close
and after final close, rather than assumed absent. Database access never opens a second
same-process descriptor while a pipy owner holds the inode.

Initial macOS observations were approximately 0.15–0.17 seconds for seeding,
0.02–0.03 seconds for the selected reads and 0.001/0.007 seconds for clean/
unclean reopen, with databases below 1 MiB. The practical absolute ceilings
are deliberately generous: 30 seconds each for seed/reads, 15 seconds for each
open/write sample, 16 MiB database and 32 MiB WAL, with a 120-second watchdog
per native child. They are behavior/performance guards, not timing goldens or a
reference/native speed ratio. Linux measurements and independent review remain
delivery gates. Delta tails, as-of, copies, historical reconstruction and deep
fork seeding are explicitly excluded; DE27 retains the relevant capabilities.
All P rows, including campaign-wide P43, remain OPEN.


## Closed SQLite oracle and lifetime witness (DE03d2)

`scripts/durable_sqlite_comparison.py run --acceptance BASELINE --output NEW`
runs a copied, pinned Node driver against Pi Memory and SQLite. Its SQLite-reopen
leg is a driver-local reconstruction of pinned Pi test `ReopeningStorage`, with
call-time delegation and reopen in `finally` after every commit, including failed
and nested helper commits; it does not import or execute that test helper. It executes the
existing11 scripted scenarios/128 operations and23 valid D2(a)–(f) scenarios/
130 operations on each backend, plus 20 exported conformance cases per Pi
backend. Native SQLite and reopen execute the same34/258 scripted inventory;
the exported TypeScript conformance is reported separately, not claimed as
native TypeScript execution. Each scenario owns a separate private store.

The comparison retains raw tagged binary64/UTF16 values and exact error name,
message, code and diagnostic stack.64 closed backend/recipe/step declarations
map only known language/backend error spellings. Pi declarations must match the
exact current raw Pi error; canonical drift or projected Pi EXPECTED is invalid
evidence.
Native entries are a conditional spelling dictionary and may go unused; an
unexpected native error remains a mismatch. 134 exact divergence pointers bind current Pi Memory and SQLite
observations, with no missing, stale or unused declaration admitted. Eight of
them are new in Pi 1.12.0: its SQLite no longer finds a document or a task by a
name with a lone surrogate, which its Memory storage and both of pipy's do. Native
values must retain Memory semantics at these points, including signed zero,
raw numeric base versions and atomic rollback differences. Negative integral
page sizes receive an integer conversion only at that API role, just like signed
cursor positions; payload numbers and raw document versions remain untouched.
Valid document scans supply both scope and `at:'current'`.

One separately closed lifetime witness retains the existing unused-ID contract:
`document-atomic/highwater-retained` returns7 in Memory/live SQLite and6 after
SQLite reopen, in both Pi and native. The preceding unused mint was not stored
by the failed commit. This agrees with the documented internal SQLite contract;
it is neither a production fix nor a broad semantic ignore. Forcing native
reopen to7 must fail comparison even though it would match live Memory.

`compare EXPECTED ACTUAL` requires raw Pi reference EXPECTED. Native ACTUAL may
contain raw or already-projected spelling: the conditional native dictionary is
idempotent, so both forms produce the same verdict. Projected files remain
hash-bound derived reports; Pi projected EXPECTED is rejected. Compare returns0 for valid paired equality,1 for a valid native
behavior mismatch and2 for invalid evidence. `run` preserves mismatch1 and its
raw/projected hash-bound report before attempting any positive controls.21 valid
behavior controls include all14 a2b controls plus reopen loss, next-ID/sequence,
signed-zero/raw-version loss, wrong error semantics and the reopen-lifetime
case. If an actual native page omits its continuation, the dependent operation
records a closed `blocked` outcome with its original cursor reference. No cursor
or Storage call is invented; the raw trace compares as mismatch1 and retains the
hash-bound mismatch report. Invalid metadata/declarations remain refusal2.

The SQLite manifest is last after the existing five-manifest cascade and binds
all native SQLite/D1/D2 source/tests and exact parent hashes. Portable hashes of
D1's delivered native workload evidence remain explicitly native evidence,
including its honest known-preview-flake exception. Fresh gate runs attest a
current baseline parent before and after execution, source/resolver/dependency
bytes, runtime versions and copied-driver identity. Two fresh complete chains
are still required for delivery. Delta/copy/history/as-of capabilities remain
DE27, product defaults do not change, and all43 P rows remain OPEN.

## Additive streaming line scanner (DE32a)

[DE32a](durable-line-scan.md) is the pure bounded scanner prerequisite, dependent only on DE00. It owns exact raw offsets and replacement-decoded sizes without retaining file contents. DE32b depends on DE31 + DE32a and retains all filesystem/reader/list/watch/shell/cancellation/spill/cleanup acceptance, including scanner wiring. DE32 remains IN_PROGRESS until both children land; DE33 still waits for full DE32 and every P row remains OPEN. DE32a landed at `52ecc1fc`; see the [delivery evidence](specs/2026-10-19-durable-execution-evidence.md#de32a-delivery-and-de04a-repaired-main-integration) for completed gates.



## Typed current documents (DE04a)

The private `documents.py` defines generic immutable `Doc` and `DocFamily` tokens
through `define_doc`/`define_doc_family`. `doc`, `retire_doc`, `snapshot` and
`asnapshot` resolve the same UTF-16 kind/key identity with explicit owner/key
keywords. Singleton keys/seeds and non-exact owners/keys/policies are refused by
the Python contract; those stricter ingress checks are not invented TypeScript
runtime overload errors. Empty family keys differ from singleton absence.
Only acquisition receives a creation seed. A same-Tx address memo reuses the
first handle/seed before duplicate seed/version admission; fresh stored access
still copies/validates its first seed without rerunning initialization.

Pinned call order matters: staged terminal candidates reject before memo lookup;
loaded existing documents bypass committed missing/terminal task guards, while
absent acquisitions reread the latest candidate after load. Retirement does not
acquire or initialize and does not require an open task or matching content
version. Final terminal task candidates retire staged members and all persisted
unknown kinds/family keys via256-item pages, deduplicated by ID. Newly created
terminal tasks skip the committed scan. Task publication ownership is resolved
from the latest task before backend admission, never from an unrelated newly
created conversation. Cache entries remain committed-only; old snapshots stay
immutable, retirement evicts each key and new retired incarnations never enter
cache. The original `RawDoc` precursor is removed outright.

`durable_documents_comparison.py run --acceptance BASELINE --sqlite D2_OUTPUT
--output NEW` consumes the actual attested D2 result plus baseline. The copied
pinned Node driver executes24 recipes A1–A9/T1–T10/P1–P3/C1–C2 on real Pi Session
and Memory. The native paired legs execute all24 with real Memory, SQLite and
SQLite-reopen in async mode. The separate native Session matrix exercises sync
and async; eighteen cases explicitly skip only same-Tx pending/held async
interleavings or unawaited operations that the blocking sync facade cannot
express. It does not invent cross-thread SyncTx authority. Full raw calls,
errors/code/stacks and Pi publications remain external hash-bound artifacts;
the lossless bounded compressed fixture is captured unit data, not a fresh gate;
it was captured from an actual release 1.12.0 run, whose A1 and C2 Storage
read counts are declared divergences (U18).
Eleven exact recipe/error spelling pairs preserve unexpected native errors as
mismatch1 and stale Pi declarations as invalid2. The Pi EXPECTED side must be
raw; native conditional spelling projection is idempotent. Snapshot absence and
omitted scan cursors use explicit role-local null observations, with raw Node
undefined retained in the raw trace. No payload/version numeric normalization
is introduced.

At DE04a delivery, Pi loaded changes forced full bases with the reference-only
`checkpointWhen:()=>true` adaptation and native used value-based suppression.
That historical capture remains byte-identical. DE04b1b3a migrates the current
driver to absent-policy deltas and captures a new expected fixture from actual
pinned execution; complete writes, stored counts and publication operations are
compared. Native loaded candidates use the exact persisted/replayed value chosen
by the owner. The actual method, structural-no-op and failure matrix is described
in [the Session delta contract](durable-session-deltas.md). [DE04b1b3b](durable-session-checkpoints.md) adds real checkpoint-policy
exceptions, actual unload and the closed `session-checkpoints-j-v1` oracle. History/as-of/fork/migrations remain
DE27; product defaults are unchanged. D1 historical
proof/source hashes identify their immutable delivered snapshot, independently
from the current source closure and migrated D1 Session tests. All43 P rows
remain OPEN.

The typed-document CLI binds all38 actually loaded upstream source modules to
its closed pinned manifest, and every loaded npm dependency file to the parent
`dependency-sha256.json` inventory. Unbound source imports or changed dependency
bytes are invalid2. Child HOME, temporary files, npm cache and empty npm config
files belong to the new output via the established `child_env` helper; native
and compare children also receive the output-local HOME. The only intentional
new predecessor entry is the phase's copied driver in its private snapshot.

DE04a landed at `e6c1239d`; exact reviewed-tree/full-check/push evidence is in
the [delivery successor](specs/2026-10-19-durable-execution-evidence.md#de04a-verified-delivery-and-de04b1a-integration-successor).

## Pure decoded durable operations (DE04b1a)

DE04b1a is LANDED at `6e3b838f`. Independent S (`DE04b1b2`) supplies [current deltas and schema2](durable-current-deltas.md), delivered at `8c8f30d7`. T (`DE04b1b1`) supplies [pure draft provenance](durable-draft-tracker.md), delivered at `71cb8c91` with [verified final gates and owner-selected J admission](specs/2026-10-19-durable-execution-evidence.md#de04b1b1-verified-delivery-and-owner-selected-j-admission). The owner selected the persisted/replayed value for callbacks, cache and publications. J (`DE04b1b3`) is complete: DE04b1b3a delivered [default deltas, count adoption and linked ops publication](durable-session-deltas.md) at `33d39457` with [verified gates and successor admission](specs/2026-10-19-durable-execution-evidence.md#de04b1b3a-verified-delivery-and-de04b1b3b-admission); DE04b1b3b completes [checkpoint callbacks, actual unload and cumulative acceptance](specs/2026-10-19-durable-execution-evidence.md#de04b1b3b-cumulative-acceptance). DE04b1b/b/DE04 and DE05 are complete; DE06b is next; DE27 retains history/as-of/fork/migrations; all43 P rows remain OPEN.

See [the pure decoded-operation contract](durable-delta-ops.md) for DE04b1a grammar, ownership and pinned comparison bounds.

Delta/tracker private mutation fixtures copy the actual shared
`agent/json_values.py` defining owner alongside the durable codec facade. Each
isolated command first passes with unmutated source, then fails semantically
with its single mutant; collection/import errors do not count as mutation kills.
The delta, tracker and current-delta source inventories bind that defining leaf.


## Typed task creation (DE05a)

[Typed task definitions and actual Session creation](durable-task-creation.md)
compose with the [private DE05b runtime](durable-task-runtime.md). Cumulative
DE05 is complete: scoped commits/memos, sequential acknowledged reservations,
explicit resume, recovery and lifecycle-owned invocation joins. All original
process-cut/atomicity/failure cells remain mapped in the acceptance ledger.
DE06b is next; full definition/ownership/cancellation/reload semantics retain
DE14/15/16/23 ownership. All43 P rows remain OPEN.


## Task runtime comparison (DE05b)

`scripts/durable_task_runtime_comparison.py` executes the pinned actual Harness
and TaskScheduler, then native Memory/SQLite/reopen. Six cases cover sequential
checkpoint progress, interrupted-running recovery, structural no-progress faults,
ordinary phase exceptions, terminal-before-late-write precedence and healthy
close rewriting the latest checkpoint. Seven schema-valid mutants and actual
CLI equal0/mismatch1/invalid2 receipts bind observations. Whole stored task
records are compared; native JSON ownership remains documented separately.

`task-runtime-v1.manifest.json` closes native/driver/test/doc sources and pinned
scheduler sources. The driver runs only from a newly attested parent reference
snapshot. `run --acceptance PARENT --output NEW` retains producer/input profiles,
loaded-module provenance, native module hashes, raw errors and process receipts.
`attest(NEW, PARENT)` revalidates the actual pair and all retained artifacts.
Only the root result receipt is excluded from its own artifact hash map;
`mutants/result.json` remains covered. Producer, `mutants/` and `processes/`
namespaces are disjoint. Native real process-death, external-effect and thread
barrier tests are additional requirements, not replaced by this paired trace.


## Canonical checkpoints (DE06b)

`scripts/durable_checkpoint_comparison.py run --acceptance <fresh-parent>
--output <new-output>` runs actual pinned Harness typed tasks and SQLite reopen,
then native canonical phases on Memory/SQLite/reopen. It compares the declared
common rich-value projection, including all original v1 registered DTO fields and
compare=False metadata. The finite `legacy-v1-dto/absent-native-nesting-v1` profile
omits only the new absent optional native nesting field at the actual typed
request-message and tool-outcome positions. Populated native nesting refuses this
legacy pair; generic user JSON is never scanned or filtered. Full new DTO fields
remain in `native-exact.json`; DE13a nesting is separately native-only evidence. The exact source input is
`tests/fixtures/durable/canonical-input-v1.json`; the closed15th manifest is
`canonical-checkpoint-v1.manifest.json`. `attest(folder, acceptance)` separately
rechecks actual source/module/input/argv/process/artifact receipts.

`finite-binary64-live-v1/persisted-json-zero-v1` preserves live phase bits and
projects negative zero only in terminal/reopened common views. Raw exact native
and Pi observations retain that difference; native committed-arena scalar types,
missing/null/unset and sign have independent checks. Native auth-owned header/
target reconstruction, rotations and family fake wires are separate evidence.
At release 1.5 three result leaves are declared divergences: Pi's Session
cache serves the negative zero of the tool details, where native reads the JSON
zero back from Storage (U18). This does not claim raw Pi arena/credential
equality or DE07 execution. See
[the complete codec contract](durable-canonical-codec.md) and
[acceptance mapping](specs/2026-10-19-durable-execution-evidence.md#de06b-canonical-checkpoint-acceptance).


## Native generation admission (DE07)

`generation-b-v1` is the sixteenth source-closed phase. Run it against a fresh
complete baseline acceptance with `scripts/durable_generation_comparison.py run
--acceptance <parent> --output <new-output>`, then independently call
`attest(output, parent)`. Its manifest is `generation-v1.manifest.json`, with the
canonical checkpoint manifest as parent and pinned generation/provider/tool/usage
and generation-test source identities. Comparator CLI0/1/2, process argv/cwd,
loaded modules/dependencies and all retained artifacts remain independently bound.

This child runs actual pinned Harness generation on SQLite and reopen. Only its
provider streamSimple boundary is a fixed fixture, following upstream generation
tests; actual pi-ai calculateCost and built-in generation, transactions, usage,
owned child creation and publication are untouched. The declared common view
covers completed answer/default all-child admission, provider/cutoff relation,
exact common assistant/model-ledger usage/cost, atomic publication, actual
close reason and explicit terminal-answer resume after reopen without another
provider request. Native Memory/SQLite/reopen observations use actual
product phases. Pi raw publications and native exact canonical records are kept
separately from the finite-binary64 common projection.

At release 1.5 the tool case's admission is a declared divergence: Pi gives the
call that the request did not offer its own `pi.tool` task, version 3, which
settles `tool_unavailable`, while native writes that result itself (DE25, U46).

Native process-death, acknowledgement/adoption, retry-limit and noncooperative
worker/finalizer proofs remain separate executable evidence. This comparison
never substitutes those as Pi observations. Root recipes/producer traces remain
immutable; mutants/malformed inputs live under mutants/, process receipts/output
under processes/. Only the root result receipt and relative stores/ database
subtree are excluded from artifact hashing; exact native records live outside
that subtree. A source-only plan or a rejected diagnostic is not acceptance.

The generation answer case calls resume and waits for actual idle/drain (on the
live Memory owner, its prior terminal notification may cause that drain);
its retained-call/state checks do not stand in for intermediate response-receipt
recovery. The tool case remains admission/open-only until DE08. Both producers
compare normalized actual model totals with the same assistant usage; a doubled
native aggregate fails even with its request-to-entry settlement map unchanged.
Actual close reason replaces the previous constant lifetime flag. The native
held-thread proof is distinct from any Pi lifecycle claim.

## Owned tool execution (DE08)

`tool-execution-b-v1` is the seventeenth source-closed phase, with
`tool-execution-v1.manifest.json` parented by the generation manifest. Run
`scripts/durable_tool_comparison.py run --acceptance <fresh-parent> --output <new-output>`,
then independently call `attest(output, parent)` in a fresh Python process.
The producer recipe is `tests/fixtures/durable/tools-input-v1.json`.
Producer/recipe paths are immutable; every mutant/malformed body lives under
mutants/, every process receipt/stream under processes/. Hash exclusions apply
only to this run's root result and relative stores/ subtree; nested result.json
and input.json files remain bound. Native exact records and Pi raw task/result/
request/usage/publication records stay outside the excluded database subtree.

Actual pinned Harness tool tasks perform prepare/intent/effect/settle, allSettled
and reopen recovery. An explicit keyed fake tool independently counts invocation
attempts and deduplicated applications; a fixed provider stream uses actual
pi-ai pricing and built-in generation/usage. Five cases cover a full owned round
with unavailable call-order results and all four stored/current replay safety
combinations. The current common profile `owned-tool-prefix-and-closed-round-c1-native-v2` compares
actual arguments/key relations/attempts/applications/preparation and acknowledged
intent, closed-round result order, fresh request/cutoff, usage presence and real
resume/idle receipt reuse. CLI0 equal, CLI1 schema-valid semantic mutants and
CLI2 malformed receipts are independently retained and attested.

Unsafe recovery still compares only its effect/replay prefix. The original
`owned-tool-prefix-and-closed-round-v1` captures retain native Milestone A
blocking unchanged. C1 versions the current native expectation: the actual
interrupted receipt points to a FAILED child, the parent completes and the
second provider request runs. This does not widen this older phase's common
projection; exact raw outcomes remain retained, and the separate C1 phase
compares its declared continuation observations. Pi creates a successor
generation task; native advances the same parent with a fresh request. Full
exposed graph compatibility is an explicit DE15/28 obligation, not whole-graph
parity. Native SIGKILL/ack/adoption/storage and actual worker/finalizer/OS-lock
proofs remain separate from Pi evidence. See [the tool contract](durable-tools.md).


DE08 extends the retained DE05b runtime producer's source accounting for the
scheduler's new graph/generation dependencies. Its manifest now explicitly
closes the complete local src inventory, and native module receipts hash every
actually imported product module, refusing any unlisted/outside-checkout origin.
The same real lazy dependency roots are imported for fresh-process attestation;
attestation verifies sources without rerunning effects. The former18-module
prelisted durable map did not bind these newly reached dependencies. Earlier
runtime recipe outcomes are unchanged; old diagnostics remain historical.

## Completed observer facts (DE09)

The eighteenth source-closed phase is
`completed-projection-v1.manifest.json`, parented by the tool manifest. Run
`scripts/durable_completed_comparison.py run --acceptance <fresh-parent> --output <new-output>`
after a fresh current parent acceptance, then call that module's actual
`attest(output, acceptance)` API in its own fresh Python process. Each phase's
postexecution attester gets a separate process; a shared interpreter's growing
`sys.modules` is not a truthful native producer inventory.

The pinned reference executes genuine `Harness` and `Conversation.watch` with
fixed synthetic provider/tool seams. Release 1.5 removed `watchEvents()`, so
automatic delivery and reconnect are observed through the conversation watch
alone (re-derived by R15-1b). It awaits automatic completed callbacks before
refreshing final records. Native
Memory/SQLite/reopen exercise the actual private completed observer. Common
facts cover completed logical role/result order, actual model ledger usage and
sum-once validation, independent commit readback, isolated listener failure,
same-store fresh-snapshot identity, observed stop and unchanged effect counts.
Provider `calculateCost` and built-in task transactions/settlement remain real.
Both raw graphs/views and exact native canonical outcomes remain bound.
Pi's successor task versus native same-parent fresh request is not flattened
into a full graph-parity claim.

The producer retains ten schema-valid semantic mutants and invokes the actual
CLI for positive0/negative1, with malformed bodies separately requiring exit2.
Raw faulted TaskRecord and doubled ledger totals with unchanged settlement keys
must fail through the actual predicates. Immutable recipes, reference/module
resolutions, all imported native module paths/hashes and process argv/cwd/
inputs/streams/reaped/group receipts are bound before and after execution.
Artifact exclusions apply only to that output root's result and native stores;
nested result.json and an ancestor named stores never disappear by basename.

Only terminal/reopened common values use the declared binary64 numeric profile;
exact native arenas retain numeric type/sign/presence and live observations are
not rewritten. The [native contract](durable-completed-projection.md) retains
separate actual SIGKILL/ack/adoption/read-ticket/SQLite-lock evidence and
caller-owned callback lifetime. Full P28 views/events/100-frame delivery,
DE26 partials, DE20/27 context, DE15/28 graph compatibility and DE27/28 request
retention remain open. All 43 whole P rows remain OPEN.

## Inspection metadata and native operator proof (DE10)

The nineteenth phase is `inspection-v1.manifest.json`, parented by completed
projection. Run `scripts/durable_inspection_comparison.py run --acceptance
<fresh-parent> --output <new-output>` and that module's real attest API in its own
fresh process. The pinned driver imports the public package and executes genuine
Harness.inspect/getTask with poisoned task callbacks. Equal/missing/newer/older
without migration and terminal records compare a declared logical metadata
profile: ordered logical live identities, stored version/status, static fit,
known reason mapping, terminal outcome tag, unchanged independent records and
zero task-code delta. Native Session-only invocation ownership remains unknown;
Pi raw task/error contents are retained and are not a redacted native report.

A separate native-only proof uses actual operator transactions, private audit,
receipt-absent uncertainty, new owned task/key, exact round replacement, durable
nonce reopen, saved usage, acknowledged intent and real invoke/finalizer times.
It includes actual terminate-held inspection. It is never labelled Pi evidence:
there is no generic upstream resolve export. Eleven common metadata mutants and
sixteen native relational mutants run actual positive0/negative1 CLI processes;
malformed protocol bodies require separate exit2. Inputs/argv/streams/process
lifetime, raw records, interpreter/module/pin/source/parent/artifact hashes remain
bound. Workflow archives do not receive these private product captures.

A fresh attester must import explicit pure lazy dependency roots matching actual
execution, without re-running effects or dropping imported paths. DE07's shared-
process contamination and a later missing lazy root are distinct failures, both
rejected by exact inventory equality. Source-only imported availability never
proves credential/material executability. [Native operations](durable-inspection.md)
retain separate process/WAL/lifetime/privacy proof and all later boundaries;
all43 whole P rows remain OPEN.

## Native headless CLI boundary (DE12)

The [headless contract](durable-headless.md) and twenty-first headless-cli-v1
manifest extend the complete cumulative chain. Actual native CLI serialization
and pinned Harness public creation/submit/wait/reopen share only a declared
logical completed-message/tool-order/effect-count/saved-usage profile. Pi has no
durable CLI export; native exits, passive privacy, explicit authorization,
signal/worker/OS-lease ownership remain native-only evidence.

The P16 protocol performs real SQLite COMMIT→SIGKILL→open→resume before first
prepare and after request preparation, with independent committed SQL readback.
The unprepared case resolves the current model. A prepared request cut with
retries disabled ends `interrupted` on both hosts. The trace compares the
model and cutoff stored at preparation, the absence of a transported API or
session, and the observed call counts. Raw exact records stay retained; no whole-P16/raw target
parity or paid exactly-once claim follows. All source, actual imported modules,
child argv/inputs/streams/process lifecycles, immutable recipes and mutant bodies
are bound by fresh pure API attesters; effects never run during attest. Each
attester requires its own fresh process and explicit pure lazy dependency roots.
Since DE45c-R1 the headless, details and reporting phases share one module
check at run and attest: the recorded native module map holds every module
of the attester's pure scope and may add the run's lazy imports (host agent,
extensions, MCP, tool rows), each a `pipy_harness` or `pipy_session` source
module inside the phase closure with its current bytes. Since DE45h4 the
checkpoint, generation, tool and completed phases apply the same rule
through one shared check in `scripts/durable_checkpoint_comparison.py`, at
run and in `attest()`: each recorded module is a `pipy_harness` source
module inside the phase closure with its current bytes, and the record
holds every module the attesting process loaded and may add the run's lazy
imports (DE44zl's `local_shell_record`, for example). Each phase raises its
own `EvidenceError`, so a refusal still exits 2 (`INVALID`).

## Normal details and next local history (DE13a)

The twenty-second `normal-details-v1.manifest.json` inherits all21 earlier closed
source/pin/tool/parent inventories. `scripts/durable_details_comparison.py run
--acceptance <fresh-parent> --output <new-output>` runs genuine pinned exported
Harness/Conversation/SQLite with a scripted first streamSimple response and
fixture tools. The next response uses the real exported OpenAI adapter/client
and SSE parser with fake fetch, plus
actual native headless CLI/SQLite execution and terminal reopen. Its own fresh
`attest(output, acceptance)` API verifies retained facts without effects.

The declared common subset is final normal result presence/value, actual next
model tool-result history, actual adapter tool wire message, reopened value,
completed raw task outcomes and counted prepare/tool/provider calls. Seven
fixtures cover absent/null/false/zero/scalar/array/
mapping. Common roles include user/assistant/toolResult only, matching native
completed snapshots; Pi's additional context-setup system entry remains in raw
records and is outside this normal-results comparison. Native arena numeric
type/sign, v1 byte identity, v2 selection and finite nested evidence remain
separately labelled native ABI proof, not whole Pi API/CLI/nesting parity.
The paired wire observation covers OpenAI completions only,
with synthetic credentials/response and no real network. Existing native `tc_`
transport IDs and Pi IDs remain exact in raw records; the common wire view
compares all tool-message field names, content and actual within-request
assistant/result correlation, without raw ID equality or whole-P15/DE33
transport parity. No progress fallback is used by this normal fixture.
Raw records stay exact. Twelve semantic controls run
real positive0/negative1 CLIs and malformed inputs separately require2. Actual
source/import/resolution/runtime/argv/streams/reaping/artifact closure is bound;
root-relative exclusions retain nested result.json and ancestor stores paths.

[The details contract](tool-details.md) retains parent DE13 and all whole P rows
OPEN. Retained progress, unsafe continuation, failed-result validation and
current callable ceilings are not implemented by this phase. Every final pure
API attester uses its own fresh process; no shared-import contamination or
re-executed effect is accepted as provenance.

## Retained reporting and ordinary failures (DE13b)

The twenty-third `retained-tool-reporting-v1.manifest.json` cumulatively inherits
all 22 previous source/pin/parent inventories. Run
`scripts/durable_reporting_comparison.py run --acceptance <fresh-parent>
--output <new-output>`, then call its pure `attest(output, acceptance)` in its own
fresh process. Producers use actual Harness/SQLite and native CLI/SQLite paths,
a scripted first model response, then the real OpenAI adapter with fake fetch.
The Harness progress clock advances normally; raw timestamps remain recorded.

Six cases cover reported details followed by absent/null final details,
ordinary failure with/without reported details, an omitted output that exceeds
the 2000-line window (P16 slice S2), and an explicit image plus signed text
above the bound (P15 slice S4). Both sides retain actual prefix
ACK snapshots, final raw tasks/results, next requests and wire bodies, next
answers, execution/preparation/provider counters and terminal reopen. The closed
manifest declares the finite shared projection and open boundaries; raw records
and `differences.json` preserve the side-specific inputs and outcomes. Normal
returns omit their output on both sides, so their output text is paired; the
truncation case pairs the `truncated` diagnostic, the diagnostic order and the
kept text. Since DE33f the native fixture declares Pi's output limits
(`OutputLimits(pi=True)`), so both windows keep the beginning with its final
newline (200 bytes dropped); before, native's window kept the end (201 bytes
dropped), a declared raw difference DE33f removed. The signed case pairs the
content order, the signature on the bounded text block, the unsigned harness
block, the next request's content, the signature after reopen and its absence
from the wire, and since DE33f the `truncated` diagnostic both sides add for
the bound (native's `[tool output truncated]` notice was the other removed
raw difference). Failed native invocations actually
retain their reported output. Pi automatic error diagnostics, native fixed recovery text,
warning spelling/stage, graph shape and policy constants differ.
Only the tool-result text-signature part of P15 is paired; the rest of row P15
stays with DE06–08, DE24 and DE33.

Twenty-one semantic controls execute actual compare CLIs (positive0/negative1),
with separate malformed2 and source/lifecycle/ACK/corrupt-receiver tests. Fresh
attestation checks exact raw-to-projection joins, next-request/CLI records,
source/module/resolution/process/artifact identities and the retained raw delta.
No producer effects execute during attest. This bounded comparison closes no
whole P row, unsafe recovery policy or general timing/RSS/storage budget.


## Interrupted execute continuation (DE13c1)

`interrupted-tool-continuation-v1` appends the twenty-fourth source-closed phase,
parented by `retained-tool-reporting-v1`. Run
`scripts/durable_interrupted_comparison.py run --acceptance <fresh-parent> --output <new-output>`
and call `attest(output, parent)` in a separate fresh Python process. The three
cases exercise unchanged safe replay, unchanged unsafe interruption and a saved
safe tool missing from the current catalog. Native uses real public SDK submit,
SQLite progress commit, process-group SIGKILL, cold actual CLI resume and
credential-free terminal reopen. Pi uses the pinned Harness and SQLite, a counted
tool, graceful close after a details ACK, cold reopen and the real OpenAI adapter
with synthetic fetch for the next answer.

These cuts are deliberately different. Native's saved prefix is visible before
the callback ACK; Pi's details ACK has returned. The common view compares
retained details, safe replay versus no repeated unsafe invocation, model error,
next-request history and saved-order tool intersection, counted preparations and
provider calls, terminal answer and unchanged persisted reopen observations.
It does not equate callback acknowledgements, counters, process-death semantics,
raw errors, private receipt layouts, graph shape or session-local read revisions.
Both complete raw sides and a differences artifact remain bound. Native's actual
receipt2 carries the interrupted full fact; Pi's raw result carries its own
interrupted diagnostic and error. Historical blocked migration stays C2.

Bridge slice R15-2b adds a fourth case, `safe_limit`, as the release 1.5
successor of the built-in parking it removed (bridge U01, the upstream test
"ends a tool call with an error result instead of running it again"). Pi cuts
a safe call off once with the test's crash: after its progress reached Storage
(`persistWithinMs: 0`), every later storage call of that Harness hangs; the
reopened Harness runs at `restartLimit: 1`. Native resumes its SIGKILL cut with
`--restart-limit 1`. Both sides run the call once, end it with its retained
output and details and the `restart_limit` cause (Pi: diagnostic code and error
detail; native: the receipt2 recovery reason and error detail), and answer the
next request. The new common field `restart_limit` records that cause.

Semantic mutants, malformed comparison bodies, raw receipt/receiver/prefix/wire
corruptions and actual child source/ACK/lifecycle controls must fail. Native
child argv, signal exit, reaping, absent process group and loaded-module hashes
are retained; pure attestation checks these receipts without starting children.
The source closure preserves every earlier phase, parent and pinned member.
Development producer observations do not substitute for final frozen-source
execute/own-fresh-attest, platform checks, full checks or independent CODE review.

## Explicit historical decisions (DE13c2)

The native [adjudication operation](durable-adjudication.md) has no asserted Pi
operator-API equivalent. Its acceptance uses genuine archived DE12/B public SDK
producers followed by current SDK/CLI decisions, explicit continuation, nonce
replay, transaction races and state/receipt/audit mutants. Default test sources
come from read-only pinned Git archives of `src` and `tests`; explicit archived
source overrides retain pinned anchors and actual per-process module origins.
These executable subsets are not labelled complete old repository snapshots.

The existing 24 phases remain cumulative with all earlier membership, parents
and immutable reference pins retained. Their owning native source closures also
bind the C2 leaves, tests and documentation. Pinned Pi interrupted execution is
the semantic reference, not a claim that Pi implements native historical audit
or nonce adjudication. Existing fresh producer/attestation, resource, supported
runtime and full validation gates still apply to each final source epoch.

## Cold generic task migration (DE14b1)

`task-migration-cold-v1` appended the twenty-sixth cumulative phase after
`restart-parking-v1`, preserving all earlier phase identities, members, parents
and immutable Pi pins. Since that phase's withdrawal at release 1.5 (R15-1b) it
follows `interrupted-tool-continuation-v1`. Run it with
`scripts/durable_migration_comparison.py run --acceptance <fresh-parent> --output <new-output>`;
its separate `attest(output, acceptance)` API validates retained evidence without
repeating either producer. Compare returns 0 for equality, 1 for a valid semantic
difference and 2 for malformed input.

Ten generic cases exercise equal signed-zero versions, fractional newer
versions, version-only migration, missing definitions, stored-newer versions,
missing migrators, cached ordinary/invalid-result failures, a task at the
restart limit and a blocked zero-valued current definition with a negative
stored version. Release 1.5 removed parking and `retryTask()`, so R15-1b
withdrew the parked-reset case (`parked-migration`); R15-2d re-adds it as
`limit-before-migration`, from actual 1.5 runs: a task seeded at the limit
with a newer definition ends `faulted` with `restart_limit` when it is
reserved, without a migration call or handler, and a fresh owner leaves it
ended. The common projection compares that terminal outcome, its task ID
spelled generically, for every case. Restore
selection treats only null as absent, matching Pi's nullish rule; zero remains
the actual current version.
Failure cases include a real later eligible task and fresh-owner restoration.
The fixtures create real tasks and explicitly seed temporary task records; these
are controlled reservation observations, not physical crash claims. Separate
native SQLite tests own SIGKILL, transaction rollback, ACK-loss and revision-aware
silence evidence.

The common projection compares committed generic task behavior and normalizes
only numeric task-version zero equivalence. Complete raw records preserve signed
zero spelling, native detached callback arguments versus Pi's stored argument
references, scheduler reservation order, private retry returns, inspection
shapes, identifiers and times. The older generic `inspection-v1` reason now maps
to `migration_failed`; the full native report has 16 fields since R15-2c and its common
Pi projection remains nine. No model/tool migration, live registry, public retry
enable or whole DE14/P07 parity follows from this profile. See
[cold task migration](durable-task-migration.md) for the native boundary.

## Owner-local restart-policy publication (DE14b2)

`restart-policy-live-v1` appends the twenty-seventh cumulative phase after
`task-migration-cold-v1`. Its closed parent/manifest chain retains every earlier
phase, source member and pinned reference. The driver is
`scripts/durable_restart_policy_live_comparison.py`; `run` requires a fresh
parent acceptance, while `attest` validates retained evidence without executing
producers. Comparison returns 0 for bounded equality, 1 for a schema-valid
semantic mismatch and 2 for invalid evidence.

The five generic cases raise a finite limit, disable the ceiling, lower before
admission, repeat a finite limit and repeat unlimited policy. Release 1.5 removed
parking and the `restart_limit` blocked reason, so R15-1b withdrew the four
parked cases; R15-2c re-adds them with 1.5 expectations from actual 1.5 runs, the
repeated finite case as `same-finite-faults`. A limit that is current when the
task is reserved and that the seeded count reaches ends the task `faulted` with
detail `restart_limit` and the upstream message (its task ID projected
generically); otherwise the task runs once. A fresh owner with any limit leaves
an ended task ended. Actual native
Session/scheduler and pinned Pi Harness owners create tasks, seed explicitly
labelled counter controls, update host policy, resume explicitly, close and
reopen with a fresh policy. These are controlled pending records, not physical
SIGKILL claims. Both complete raw record streams remain available; the common
projection compares task/counter preservation, invocation counts and the
explicit-resume/fresh-owner outcomes. Eleven schema-valid mutations distinguish
those observables. Invalid evidence remains a separate refusal.

Pi receives a changed `HarnessOptions.settings` host object, not an invented
setter API. Release 1.5 has no parked branch: every case waits for actual graph
idle after its explicit resume, which also enables scheduling. Native boolean ACK, lack of setter notification/enable, async
transport, raw Python numeric inputs and owner-versus-standalone inspection are
side-specific observations. This profile grants no Product live setting,
listener/registry/handover, physical crash/resource or whole parent parity claim.
The [private implementation contract](specs/2026-10-28-de14b2-live-restart-policy-plan.md)
and [evidence record](evidence/2026-10-28-de14b2-live-restart-policy.md) distinguish
source preparation, development execution and final acceptance.

## Missing-definition root orphan (DE14b4)

`task-orphan-missing-definition-v1` extends the definition-publication comparison
with five bounded cases: Memory warm, SQLite warm, unmarked cold reopen,
explicit parked metadata control, and terminal repeat after definition install.
The private native API and real Pi Harness retain complete TaskRecords, ACKs,
documents, storage batches, callback SQLite rows and backend revisions. The
common view maps Pi's immediate `marked` ACK to native `orphaned` only when the
actual terminal missing-task outcome is present; repeated terminal ACKs remain
unchanged. The parked seed is a typed control, not a physical crash. Release 1.5
removed parking, so R15-1b withdrew the parked control
(`sqlite-parked-control`); R15-2d re-adds it from actual 1.5 runs: the seeded
control inspects as blocked `missing_task` instead of `restart_limit`, and the
paused owner orphans it like the other cases.

The native strict all-page graph/incoming-waiter refusals and lifecycle/error
surface are separate from Pi's broader abort semantics. The actual Harness
cleanup hook remains installed: its generic guard returns before presentation
document access, while terminal and task-document writes still occur. Task
documents are current-only; SQLite retirement removes their revisions, Memory
has no numeric history, and unrelated rewindable conversation history remains
under existing storage policy. No backend policy or public Product abort API is
added. See the [contract](specs/de14b4-orphan-missing-definition.md) and
[evidence qualifications](evidence/de14b4-orphan-missing-definition.md).


## Older-definition root orphan profile (DE14b5)

The registered `task-orphan-task-too-old-v1` child follows missing-definition phase29
with parent key `orphan_missing_definition`. It uses genuine stored-v2/available-v1
paused warm and cold owners and the actual pinned Pi Harness outcome hook.
Pi's immediate `marked` ACK maps to native `orphaned` only with a retained terminal
`task_too_old` outcome. Full records, creation callback baseline, documents and
backend revisions remain raw evidence. Native strict refusals and Python numeric
domain controls are separate from broader Pi abort behavior. Existing phase IDs,
ordered members, Pi pins and edges are preserved while necessary derived source
and parent digests refresh. Direct development on integrated tree `4bc5800d`
on 2026-10-29 passed the full new reference module (40 cases), five native and five actual
Full-Harness Pi cases, and 31 expected CLI statuses. This is bounded development,
not a fresh cumulative chain or final platform/resource claim. See
[B5 requirements](specs/de14b5-orphan-task-too-old-tests.md) and
[source-qualified evidence](evidence/de14b5-orphan-task-too-old.md).

## Observed failed-migration root orphan profile (DE14b6)

Phase31 `task-orphan-failed-migration-v1` follows phase30 through parent key
`orphan_task_too_old`. Its common projection is
`generic-pending-observed-migration-failed-orphan-common-v1`. Real Full Harness
Pi first observes one migration failure while enabled, then settles the inactive
target on its actual line; native common success uses real retired-enabled
admission. Native paused controls are separate, and an uncached Pi abort that
could invoke migration is outside this projection. Keep the installed outcome
hook, raw ACKs, records, callback/storage trajectories and backend retention
qualifications. Release 1.5 removed parking, so R15-1b withdrew its parked
control (`sqlite-parked-control`); R15-2d replaces it with `sqlite-limit-fault`,
from actual 1.5 runs: the enabled owner ends the control, seeded at the limit
after the observed failure, `faulted` with `restart_limit` when it next
reserves it, in one commit that also retires its task documents, and the
explicit action then reports `terminal`. Map Pi `marked` to native `orphaned` only when the actual terminal
outcome proves `migration_failed`. Terminal-repeat fixtures await the real
successor publication drain before applying the existing native admission rule.

Existing30 IDs/order/members/Pi pins/edges remain, with genuine derived digest
refreshes. The [matrix](specs/de14b6-orphan-failed-migration-tests.md) and
[evidence](evidence/de14b6-orphan-failed-migration.md) distinguish development from
subsequent cumulative APIs/chains, CODE and final acceptance.

## Absent migration-handler root orphan profile (DE14b7)

The bounded `task-orphan-missing-migration-v1` profile follows the observed-failure
profile through parent key `orphan_failed_migration`; its common projection is
`generic-pending-missing-migration-orphan-common-v1`. Genuine older pending tasks
reopen with strictly newer callback-absent code, initially disabled. The real Pi
Full Harness and installed outcome hook remain in use. Retain its actual
`missingMigration` report/error and inspection trajectory alongside raw records,
callbacks, documents and revisions. Pi's private cache transition is source-derived,
not a measured private-cache census. Native structural eligibility performs no
migration attempt and does not manufacture B6 failure authority. Map Pi `marked`
to native `orphaned` only with the immediate terminal `migration_failed` outcome.
Native strict refusals remain separate from general Pi abort behavior.

Existing31 IDs, ordered members, Pi pins and edge identities are preserved; source
and parent digests refresh when their actual inputs change. The
[matrix](specs/de14b7-orphan-missing-migration-tests.md) distinguishes requirements
from [dated execution evidence](evidence/de14b7-orphan-missing-migration.md).
Profile registration and acceptance require the integrated source closure; direct
producer development alone is not a cumulative configuration or attestation gate.

## Ordinary-owned-live oracle boundary (DE15a)

At the 2026-10-29 core checkpoint, the bounded reference profile was a requirement,
not a registered or executed cumulative phase. Its proposed ancestry follows
`orphan_missing_migration`; no new manifest/configuration is established by the
core query or this documentation.

The [contract](specs/de15a-ordinary-owned-live.md) limits the common projection to
native ownership booleans versus genuine public Pi held-completion/release
boundaries. The oracle must use Full Harness watch/read/terminal observations,
not private `#ownedLive` instrumentation or idle/time-based success. Native ended
intermediates are direct real Tx terminalizations with execution disabled; raw
outcomes, timestamps, callbacks and lifecycle differences remain visible. Neither
native completing parity nor unchanged old-profile acceptance follows from this
future comparison. See the [dated evidence](evidence/de15a-ordinary-owned-live.md).

### Integrated ordinary-owned-live profile

`task-ordinary-owned-live-v1` extends the recipe after `orphan_missing_migration`
with common profile `ordinary-owned-live-held-completion-common-v1`. Three finite
schedules retain native direct-Tx versus actual public Pi held/release observations,
including cold SQLite. Real candidate/global-validation/lifetime tests remain
native-only. The new closure includes the query, core and both broad files, all
seven reference files and the three DE15a documents; old32 identities, order,
immutable Pi pins and parent edges are preserved while necessary digests refresh.
The dated isolated results are evidence for their own source, not a claim that
configuration, parent chains or the eventual final source already executed.

## Product same-task retry reference boundary

Release 1.5 removed `retryTask()`, so R15-1b withdrew this phase: its manifest
is a closed retirement record with successor R15-2, and the 1.4 receipts below
stay historical. The bounded `task-product-retry-enable-v1` comparison followed
`ordinary_owned_live` as phase34 and retained real Pi FullHarness retry admission.
Pi `waitForTask` and `waitForIdle` themselves enable scheduling, so they cannot
prove retry enablement: observe retry's void ACK and an actually held callback
plus public task state before those waits, then use waits only after release.
Genuine parked work requires an observed running cut/reopen and recovery, not a
seeded counter. Native Product exposes a reset/admission ACK and owns continuation;
its selected-profile authority and physical close are native-specific raw facts.
No new comparison PASS follows from source authoring or earlier DE15a evidence.
The DE15a read-only query was delivered at `2da6ee7`; its graph oracle remains
separate from this Product continuation change and still grants no dispatch.

Its two cases cover genuine SQLite parking/cut/reopen and live no-op admission.
The common projection is `bounded-retry-admission-owned-progress-common-v1`.
The native Tool target is terminal at its held follow-up provider, while the Pi
generic target is still running; the native Product continuation remains pending.
This difference stays in raw records rather than forcing a second tool effect or
claiming Task-state parity. Core/Broad/reference results in the
[dated ledger](specs/2026-10-19-durable-execution-evidence.md#de14a1-product-retry-continuation)
belong to their own source epochs. Configuration and receipt attestation must
validate the actual new leaf and cumulative source closure.

## Selected model request cases

After the pinned `reference` command above succeeds, run the selected upstream
Vitest cases with the same Node on PATH. Supply a new output directory per run.

```sh
uv run python scripts/durable_model_cases.py request-interruption \
  --reference "$scratch/reference" --output "$scratch/request-interruption"
```

The driver runs both SQLite restart tests with retries disabled. It measures
each Faux provider's call count and reads the reopened submission status.
`observed.jsonl` retains the measurements. Exit 0 means they match the
checked-in fixture. The [native U04 cases](durable-sleep-retry.md#native-provider-settings-and-recovery) exercise the corresponding provider calls, task endings and deadlines.

Use `answer-thinking` with the same command and a new output directory to
run the upstream streamed/polled generation test. The driver records the
reasoning option on each model call, reads each submission's stored answer by
ID and counts deferred fetches. `tests/durable/test_answer_thinking_level.py`
builds the same observation from native streamed and polled answers and
matches it against the fixture (U50).

Use `model-identity` to exercise the Harness's wrapped `streamSimple` method.
Three synthetic calls cover default Pi attribution, a host override, and
request-level `attribution: null` over that host. The fixture includes the
received identity, a forwarded session ID, and the Pi method receiver check.
Run `pytest tests/durable/test_client_identity_capture.py -k reconstructed_model`
to compare the same options at the reconstructed native provider on the
OpenAI completions wire. Both probes record only synthetic request options.

Use `uncharged-sleep` to run the upstream test in which the host dies while a
generation sleeps in a retry and again while it waits for its tool. The
driver records the provider calls before each host, the first and last
generation record each host reads and the final submission status.
`tests/durable/test_uncharged_sleep.py` compares them with native host death
on Memory and SQLite.

## Tool search comparison (DE34e)

Phase `tool-search-v1` reruns the two Pi captures of tool search over a
verified [current reference](#the-current-reference-pi-1120) (with Node
26.13.0 first on `PATH`) and compares them with the committed fixtures:

```sh
uv run python scripts/durable_tool_search_comparison.py \
  --reference "$scratch/current" --output "$scratch/tool-search"
uv run pytest -q tests/durable/test_durable_search.py \
  tests/durable/test_tool_search_comparison.py tests/durable/test_tool_search_phase.py
```

The script checks the reference receipt and inventories, the runtime pin,
the Pi sources and native closure of
`tests/fixtures/durable/tool-search-v1.manifest.json`, then runs
`scripts/durable_reference/search_capture.mts` over
`search_cases.py`'s cases and
`scripts/durable_reference/cases/tool-search.mts` (copied into the
snapshot root for the run and removed after) and compares their output
with `tool-search-rank-v1.expected.json` and
`tool-search-v1.expected.json`. Exit 0 means both equal, 1 a mismatch,
2 invalid evidence. `result.json` records the hashes of what it compared.
The script attests the Pi side; the pytest files of the manifest's closure
compare native with the same fixtures and mask only the declared
differences ([work order](specs/2026-12-08-durable-de34-slices.md#de34e-acceptance)).

## Codemode output comparison (DE37d)

Phase `codemode-output-v1` reruns Pi durable 1.12.0's code mode result
layout (`formatResult` of `packages/durable/src/codemode/output.ts`) over a
verified [current reference](#the-current-reference-pi-1120) and compares it with the committed capture:

```sh
uv run python scripts/durable_codemode_output_comparison.py \
  --reference "$scratch/current" --output "$scratch/codemode-output"
uv run pytest -q tests/durable/test_codemode_output_comparison.py \
  tests/durable/test_codemode_output_phase.py
```

The script checks the reference, the runtime pin, the Pi sources and
native closure of
`tests/fixtures/durable/codemode-output-v1.manifest.json`, then runs
`scripts/durable_reference/codemode_output_capture.mts` over the cases of
`codemode_output_cases.py` and compares its output with
`codemode-output-v1.expected.json`. The capture runs each case twice, with
Pi's limits (4 MiB, 100 000 lines; content kept as block digests) and with
the native output bound (51 200 bytes, 2000 lines), with a writer that
records each file's name, SHA-256 and length. Exit 0 means equal, 1 a
mismatch, 2 invalid evidence; a string of Pi's that holds half a surrogate
pair (the `cut-boundary` case) is accepted, every other value must pass
the strict JSON checks. The script attests the Pi side; the comparison
test runs native `format_result` over the same cases with the native bound
(console lines as `print()` writes, a value as a last `text()` item, a
script error's stack as its message) and compares content, `fullOutputPath`
and the writes by file name under the declared projections `error-label`,
`cut-boundary` and `images-shown`, each required to change the cases that
declare it ([work order](specs/2026-12-08-durable-de37-slices.md#de37d-decisions-2026-12-10)).

## Codemode models comparison (DE38c2)

Phase `codemode-models-v1` reruns the seven cases of Pi durable 1.12.0's
`packages/durable/test/codemode-models.test.ts` and the generic-global
restart trace of `codemode.test.ts` over a verified
[current reference](#the-current-reference-pi-1120) (with Node 26.13.0 first
on `PATH`) and
compares the output with the committed capture:

```sh
uv run python scripts/durable_codemode_models_comparison.py \
  --reference "$scratch/current" --output "$scratch/codemode-models"
uv run pytest -q tests/durable/test_codemode_models_comparison.py \
  tests/durable/test_codemode_models_phase.py
```

The script checks the reference receipt and inventories, the runtime pin,
the Pi sources, the native closure and the declared differences of
`tests/fixtures/durable/codemode-models-v1.manifest.json`, then runs
`scripts/durable_reference/cases/codemode-models.mts` (copied into the
snapshot root for the run and removed after) and compares its output with
`codemode-models-v1.expected.json`. Exit 0 means equal, 1 a mismatch, 2
invalid evidence. The driver runs Pi's `modelsChat()` (the `test`
provider's classifier `judge` with a planted header and image model
`painter`) through the faux chat and the real VM on `MemoryStorage`, and
the counter global across a SQLite close and reopen with a replacement
executor. Per case it records the returned value, the unshown-image note,
the spill, the image blocks, the details rows, the provider's request
counts and high-water mark, the paid children with each settlement's
usage, the `pi.usage.tools` ledger and whether the planted header value
appears in any stored commit. The script attests the Pi side; the
comparison test runs the same scripts in Python on Memory and SQLite and
compares them after the manifest's declared differences, each projected
only for the cases it names and required to change them, and three
negative controls (a fifth concurrent start, a leaked header, a double
charge) must be reported. The live capability probe is separate and calls
a provider only when its auth is configured:

```sh
uv run python scripts/durable_codemode_models_probe.py
```

It prints each operation's model and `stopReason`, or why it skipped,
and nothing else of a result
([work order](specs/2026-12-09-durable-de38-slices.md#de38c2-decisions-2026-12-12)).

## Native codemode journal fixture (DE35c)

`tests/fixtures/durable/codemode-journal-v1.expected.json` is a native
fixture, not a Pi capture: Pi's durable code mode runs JavaScript, pipy's
runs Python. Its manifest `codemode-journal-v1.manifest.json` has the
comparison manifests' fields (`reference_commit`, `sources` with the
SHA256 of the Pi files at the pin, `closure` with the native files) and
`declared_differences`: per difference its `id`, the Pi source and what
Pi does, what pipy does, and the owner (a DE35 decision or the slice that
removes it). No reference run is needed:

```sh
uv run pytest -q tests/durable/test_codemode_journal_fixture.py
PIPY_PI_SOURCE=/Users/jochen/src/pi-mono \
  uv run pytest -q tests/durable/test_codemode_journal_fixture.py \
  -k pi_sources
```

The tests need the codemode extra and the installed runtime
([Python codemode](codemode.md)); the second command checks the `sources`
pins against a Pi checkout that has the pinned commit. To rewrite the
fixture after an intended change, run the file serially with
`PIPY_CODEMODE_JOURNAL_FIXTURE=write`, run it again without it, and rehash
the manifests. The pinned comparison of the durable tool with Pi is
DE38c's ([work order](specs/2026-12-08-durable-de35-slices.md#de35c-acceptance)).

## Native codemode replay fixture (DE36d)

`tests/fixtures/durable/codemode-replay-v1.expected.json` pins the rerun
traces of the durable code mode (DE36) for Pi's restart and divergence
cases (`test/codemode.test.ts` at the pin; the test names the Pi case of
each scenario): replay in journal order, arrival order, globals from the
journal, release of a rerun without entries, a count recorded on replay,
and one scenario per divergence text. Each runs on Memory and SQLite
through an in-process rerun and must equal its one value. The manifest
`codemode-replay-v1.manifest.json` has the same fields as
`codemode-journal-v1`'s; its `declared_differences` carry
`codemode-journal-v1`'s and DE36's own (globals without effects, a sandbox
ended from outside, one read for `earlier`, JSON equality, the journaled
local refusal, children ended in the closing commit, pinned limits,
argument previews, the `describe` spelling). The restart stress test
belongs to the same evidence:

```sh
uv run pytest -q tests/durable/test_codemode_replay_fixture.py
PIPY_PI_SOURCE=/Users/jochen/src/pi-mono \
  uv run pytest -q tests/durable/test_codemode_replay_fixture.py \
  -k pi_sources
uv run pytest -q -n 2 tests/durable/test_codemode_replay_stress.py
```

The second command checks the `sources` pins and that every scenario's Pi
case exists in the pinned `codemode.test.ts`. The stress test prints each
seed and has it in the test id (`[<script>-<seed>]`), so a failing seed
reruns with `-k`. To rewrite the fixture after an intended change, run its
file serially with `PIPY_CODEMODE_REPLAY_FIXTURE=write`, run it again
without it, and rehash the manifests
([work order](specs/2026-12-08-durable-de36-slices.md#de36d-acceptance)).

## Coding tools comparison (DE33g)

Phase `coding-tools-v1` reruns Pi durable 1.12.0's `createCodingTools`
tools and `createPowerShellTool` over the cases of
`scripts/durable_reference/coding_tools_cases.py` in the pinned Node (over
a [current reference](#the-current-reference-pi-1120)) and compares
the output with the committed capture:

```sh
uv run python scripts/durable_coding_tools_comparison.py \
  --reference "$scratch/current" --output "$scratch/coding-tools"
uv run pytest -q tests/durable/test_coding_tools_comparison.py \
  tests/durable/test_coding_tools_phase.py
```

The script checks the reference receipt and inventories, the runtime pin,
the Pi sources and native closure of
`tests/fixtures/durable/coding-tools-v1.manifest.json`, then runs
`scripts/durable_reference/coding_tools_capture.mts` from outside the
snapshot (it imports the snapshot's sources through the source resolver
and Photon's WebAssembly from the installed package) and compares its
output with `coding-tools-v1.expected.json`. Exit 0 means equal, 1 a
mismatch, 2 invalid evidence; `result.json` records the hashes of what it
compared. The script attests the Pi side; the pytest files of the
manifest's closure run pipy's tools over the same cases and a Python
environment with the same rules
([coding tools](durable-coding-tools.md#the-pinned-comparison-de33g),
[work order](specs/2026-12-08-durable-de33-slices.md#de33g-acceptance)).

## Environment conformance comparison (DE32b7)

Phase `env-conformance-suite-v1` reruns Pi durable 1.12.0's
`createEnvConformance` on `NodeExecutionEnv` in the pinned Node (over
a [current reference](#the-current-reference-pi-1120)) and compares
the output with the committed capture:

```sh
uv run python scripts/durable_env_conformance_comparison.py \
  --reference "$scratch/current" --output "$scratch/env-conformance"
uv run pytest -q tests/durable/test_env_conformance_comparison.py \
  tests/durable/test_env_conformance_phase.py
```

The script checks the reference receipt and inventories, the runtime pin,
the Pi sources and native closure of
`tests/fixtures/durable/env-conformance-suite-v1.manifest.json`, then runs
`scripts/durable_reference/env_conformance_capture.mts` from outside the
snapshot (it imports `testing/env-conformance.ts`, `testing/assertions.ts`
and `env/node.ts` through the source resolver, and Vitest's `expect` from
the installed package). The capture holds the inventory of every case
(symbolic links and listing on, in Pi's order, with each case's timeout)
and the outcome of each case Pi's `env-node-conformance.test.ts` registers
on POSIX, with the default watcher and polling every 100 ms. Exit 0 means
equal, 1 a mismatch, 2 invalid evidence; `result.json` records the hashes
of what it compared. The name differs from the baseline trace case
`env-conformance-v1` above, which captures two exported Node scenarios.
The script attests the Pi side; the pytest files of the manifest's
closure run every native case on both native adapters and compare each
with Pi's outcome ([environments](durable-env.md#conformance),
[work order](specs/2026-12-08-durable-de32b-slices.md#de32b7-acceptance)).

## Portable JSONL line format (DE40a)

Pi durable 1.5.0 stores each commit as one UTF-8 line in `main.jsonl`.
Live tasks and document contents go into per-ID sidecars. The commit marker
names each sidecar record by ID and ordinal. Ordinals start at zero for each
commit and count across all its sidecars. Terminal tasks stay in the marker.
The private Memory preparation resolves a document copy to a creation before
encoding. Replay can supply a sequence with a gap. Adopting a preparation
requires the same published Memory state it started from.

The native codec preserves Python numeric types, signed zero, insertion order
and individual surrogate code points. For example, an escaped surrogate pair
remains two code points and a literal UTF-8 astral character remains one.
Document versions use the finite numeric domain of native Storage. The
[format decisions](specs/2026-12-08-durable-de40-slices.md#design-decisions)
describe where native and Pi bytes differ.

## Portable JSONL publication and recovery (DE40b)

`open_jsonl_storage(path, mode="create" | "open", fsync=False)` in
`durable/jsonl.py` owns a store directory and returns a `JsonlStorage`.
No product path opens it. A commit appends every affected sidecar once,
flushes them when `fsync` is on, then appends all markers of the call in one
write of `main.jsonl`. Without `fsync` a commit survives the end of the
process only; nothing is claimed for a power, kernel or filesystem failure.
With `fsync` the sidecars are flushed before the markers, but `main.jsonl`
itself is not flushed on publication and no directory is flushed, so an
acknowledged tail commit can still disappear after a power failure. A power
failure can also lose a new sidecar's directory entry while the marker that
confirms it survives; the next open then refuses the store as missing
confirmed data. The flush is plain `os.fsync`, which on macOS does not flush
the drive's cache (`F_FULLFSYNC`), the same as Node's `fsync` in Pi.
Memory adopts the call only after the markers' write, so a
reader blocked during the append never sees unwritten state. A failure from
the first append until the adoption poisons the instance
(`JsonlStoragePoisonedError`); it must be reopened. Opening truncates torn
and unconfirmed tails, removes leftover `.reclaim` files and replays every
marker with its own sequence. Missing required data, out-of-order records
and malformed lines refuse the open with `JsonlCorruptionError`, which quotes
no stored value. The factory locks the directory like the SQLite owner,
allows only store file names in it and keeps it `0700` with `0600` files.
`tests/durable/test_durable_jsonl.py` ports Pi's publication, recovery
and reclamation cases ([work order](specs/2026-12-08-durable-de40-slices.md#de40b-acceptance)).

### Sidecar reclamation (DE40b2)

After the markers are published, a new base for a current-only document
replaces its sidecar with that base and the later deltas. Retiring the
document removes its sidecar. A task with a live sidecar loses it when
the call leaves the task terminal. Rewindable documents retain every
revision, including after retirement. The markers remain in `main.jsonl`.

Reclamation holds the commit lock until the replacement or removal finishes.
Receipts run after the lock is released, so a receipt can safely commit
another delta. A replacement is written to a sibling `.reclaim` file and
renamed over its sidecar. With `fsync=True`, the store flushes `main.jsonl`
once before reclamation and flushes each replacement before rename.
A failed authorizing flush
defers all reclamation. A failed file operation defers work on that file.
The published state remains usable and opening the store retries the work.
Plain `fsync` and the absence of a directory flush still allow a power
failure to leave a rename or removal without its authorizing marker.

Recovery accepts missing current-only content when a later confirmed
base or a retirement supersedes it, including a retirement in the same
marker. It replays the original lifecycle with temporary base content
until the real base or retirement takes effect. A missing live task
record needs a later terminal write for the same ID, even within a
marker. If the task subsequently became live again, recovery requires
the newer live records.

To reproduce the captured marker and sidecar text, use Node v26.13.0 (the
version the fixture records) and a local pi-mono clone containing the pinned
release. The driver reads the encoder directly from Git at `145f6b3a` and
writes the Node version it ran under into its output, so under another Node
release the comparison below also shows that `node` line.

```sh
python3 -I scripts/durable_reference/jsonl_format_cases.py |
  node scripts/durable_reference/jsonl_format_capture.mts /path/to/pi-mono |
  diff - tests/fixtures/durable/jsonl-format-v1.expected.json
```

## Frozen parity inventory (DE45a)

The DE45 audit counts its items from one frozen worksheet,
`tests/fixtures/durable/parity-inventory-v1.json`. It holds every named
export of the pinned package's 19 `exports` subpaths, every case of the
storage and env conformance registrars with its capability guard, every
registrar call in the pinned package tests, P01–P43 with their DE45 audit
slice and checklist evidence modules, U01–U61 with their bridge class, and
the preregistered DE45 workloads, cuts, projections and budgets:

```sh
uv run python scripts/durable_parity_inventory.py check
uv run python scripts/durable_parity_inventory.py check \
  --pi-source /Users/jochen/src/pi-mono
uv run pytest -q tests/durable/test_parity_inventory.py
```

`check` compares the worksheet with the plan matrix, the release 1.5 bridge,
the DE45 checklist and worker order, `coverage.json` and the preregistration
digest recorded in the DE45 spec. With `--pi-source` it also reads the
exact pin and tree through read-only `git show` with replacement objects
disabled (no archive, install or Node). It diffs the exports, registrar
cases and registrations, including the sha256 of the raw bytes of every
pinned file it read. The worksheet stays at the release it was frozen at,
1.5.0; the comparison runner has moved on. Without `--pi-source` the check still refuses a
worksheet with an empty group, a duplicate item or an unclassified item; a
malformed worksheet exits 2. Exit 0 means no difference, 1
lists missing, duplicate, stale, changed or unclassified items, and 2 means
invalid input or an unavailable pin. Unsupported export forms (`export *`,
default exports), names that are not one plain literal and cases under any
guard other than a braced `if` with a plain capability condition are refused
instead of skipped. The scanner is a strict whitelist for the shapes the
hash-pinned tree uses, not a TypeScript parser: a new pin that uses another
shape fails with exit 2 and needs an extended scanner and a re-reviewed
worksheet. Each item is `included`, `type`, `excluded` (with a reason and
its portable P ID where one exists) or `provenance`. The classification
decisions are in the
[DE45 work order](specs/2026-12-09-durable-de45-slices.md#de45a-frozen-inventory-and-preregistration).

## Same-host budget baselines (DE45a2)

DE45g compares the time/RSS cells that have no absolute ceiling with a
baseline taken on the same host from the pre-switch build.
`scripts/durable_budget_baselines.py` owns those workloads (DE27f write
tail and checkpoint, DE28f publication with 16 watchers at 1/4/16 MiB,
fanout reopen after SIGKILL with 32/128 tasks, and since DE45g7 100/1,000
codemode journal deliveries after SIGKILL of the real pinned guest) and
records one sample per call. Run every sample alone in an exclusive slot; `measure` records the
host load before and after the sample and appends one line to the samples
file:

```sh
uv run python scripts/durable_budget_baselines.py cells
heavy-slot --exclusive -- timeout 600 \
  .venv/bin/python -I scripts/durable_budget_baselines.py measure \
  --cell de27f-write-tail/sqlite/512 --build ae866625 \
  --samples tests/fixtures/durable/budget-baselines-v1.samples.jsonl \
  --timeout 540
uv run python scripts/durable_budget_baselines.py aggregate \
  --samples tests/fixtures/durable/budget-baselines-v1.samples.jsonl \
  --out tests/fixtures/durable/budget-baselines-v1.json
uv run python scripts/durable_budget_baselines.py check \
  --samples tests/fixtures/durable/budget-baselines-v1.samples.jsonl \
  --baselines tests/fixtures/durable/budget-baselines-v1.json
uv run pytest -q tests/durable/test_budget_baselines.py
```

`--build` names the measured commit; `measure` refuses when this
checkout's `src` is not that commit's `src` tree or has local changes.
Give the 16 MiB publication cells `timeout 2400` and `--timeout 2340`
(the 4 MiB cells `timeout 900` and `--timeout 840`); `--timeout` is the
sample's own watchdog inside the slot. A sample is noisy when
the 1-minute load was above 2 before or after it. `--exclusive` does not
empty the pool (it takes the exclusive lock and one slot), so `measure`
also records the other holders of its pool (`heavy-slot --status`) right
before the sample and every admission in the pool's log while it ran; a
sample with any of them, or run outside a slot, is overlapped. So is a
sample with another holder in the status read after it (`held_at_end`)
and a sample without proof of its own slot (its `unproven` list): the
status does not show that slot held, the pool log has no admission of it
at or before the sample whose pid is the sample's process or a parent,
the status after the sample failed, or the log kept changing over five
reads one second apart. Samples measured before 22:00 UTC on 2026-12-10
carry neither list and are judged on the lists they carry; the aggregate
refuses a later sample without them. The
baseline of a cell is the median of its first five quiet samples
(successful, not noisy, not overlapped; p95 latency and peak RSS), and a
cell with fewer is `pending-quiet`. A raw line with a `superseded` reason
stays in the file and is counted but never used. The samples that are not
superseded must share one build and one host, and each cell's samples
one machine record (OS, CPU, Python, SQLite); a cell whose record differs
from the file's names its own `machine` (DE45g7: atlas moved from macOS
27.2.1 to 27.3 after the first 16 cells). Measure a baseline with the
interpreter of the earlier samples (on atlas Python 3.15.2 with SQLite
3.53.1, for example `UV_PYTHON=3.15.2 uv sync` in a checkout holding the
baseline build's `src`). The first 16 cells are baselines since 2026-12-15
([DE45q](specs/2026-12-09-durable-de45-slices.md#de45q-quiet-window-measurements-on-atlas));
of the two WASI cells (DE45g7) `wasi-journal-reopen/sqlite/100` is a
baseline since DE45q6 (2026-12-16) and `/1000` is `pending-quiet` (three
of five quiet samples since DE45q7, 2026-12-18). A two-hour sample adds a
busy core, so on atlas it ends quiet only when the host's own load stays
below about 1. Their workload needs the codemode runtime installed
for the measuring user; a 1,000-delivery sample takes about 10 minutes on
main and hours on `ae866625` (give it `timeout 14400` and
`--timeout 14340` there), and the night run's exact commands are in the
[DE45g7 record](specs/2026-12-09-durable-de45-slices.md#de45g7-the-wasi-journal-delivery-budget-cells).
Each cell has its own workload
digest, so adding a cell keeps the samples of the others. The aggregate also lists the
items this build cannot baseline (DE38, DE44h) with
their owners and reasons (`PENDING` in the driver); `check` exits 1 when the aggregate or the workload digest
differs from the samples. Decisions and the pending items are in the
[DE45 work order](specs/2026-12-09-durable-de45-slices.md#de45a2-same-host-baselines-and-candidate-re-read).

## Group-commit comparison and D1 (DE45f)

`scripts/durable_group_commit_probe.py` runs the conc probe of Pi's
`group-commit.md` §9 for the D1 decision: two faux workloads (one tool;
three parallel tools; each ends in an answer streamed in 16-character
chunks) on 1, 8, 32, 64 and 128 independent conversations in one Session,
0/1/4/20 ms slept before every storage call (commit or read), on Memory and
local SQLite (WAL, `synchronous` NORMAL on both sides). Three engines run
each cell:

- `pi-grouped`: unmodified Pi `f9a26365`, run by
  `scripts/durable_reference/group_commit_probe.mts` (one Harness, the faux
  provider, a Storage proxy that sleeps and records each call's batches);
- `pi-serial`: the same snapshot with `const MAX_OUTSTANDING = 1;` in
  `packages/durable/src/session/session.ts`, the only change. A Session
  job then starts only after the previous job's outcome was delivered, which
  for a writing job is after its publication: D1's schedule, one batch per
  call (the batch histogram shows it);
- `pipy-d1`: unmodified pipy, run by `scripts/durable_group_commit_native.py`
  (Session, TaskScheduler, the generation and tool tasks, the
  provider fake of `test_deferred_progress.py`). It records each Session
  line ticket's queue entry and grant and the run (conversation) whose job
  it is; a reservation pass's tickets go to the run it selects.

```sh
ws=$(mktemp -d /tmp/pipy-de45f.XXXXXX)
uv run python -I scripts/durable_group_commit_probe.py snapshot \
  --pi-source /Users/jochen/src/pi-mono --out "$ws/snapshots"
uv run python -I scripts/durable_group_commit_probe.py cells
heavy-slot --exclusive -- timeout 3600 \
  .venv/bin/python -I scripts/durable_group_commit_probe.py measure \
  --cell one-tool/sqlite/0ms/32 --snapshots "$ws/snapshots" \
  --samples tests/fixtures/durable/group-commit-d1-v1.samples.jsonl --timeout 900
uv run python -I scripts/durable_group_commit_probe.py aggregate \
  --samples tests/fixtures/durable/group-commit-d1-v1.samples.jsonl \
  --out tests/fixtures/durable/group-commit-d1-v1.json
uv run pytest -q tests/durable/test_group_commit_probe.py tests/durable/test_de45f_inflight_d1.py
```

`snapshot` takes `git archive` of the pin (tree checked), installs it with
`npm ci --offline --ignore-scripts` from the local npm cache only, and
copies it with the control line; `snapshot` records the archived bytes of
every file of the pinned tree and `measure` checks both snapshots against
them (outside `node_modules`; the serial one differs in the control line
only). Node is the host's (`node --version` is
in each sample). One `measure` is one cell sample: one warm-up run per
engine, then five measured runs per engine in alternating order, each a
fresh process with a private store; peak RSS and CPU come from `wait4`.
Each run asserts the correctness checks first (every run done, one tool
result per call, the streamed answer, received seqs strictly increasing, a
run's last entry stored before its wait ended, and for SQLite every
conversation present after reopen). The host load, the heavy-slot overlap
evidence and the noisy flag are DE45a2's; `measure` exits 99 without a
sample when the 1-minute load is above 0.9 at its start, and a sample
counts only with every run of every engine present and successful. `aggregate` writes the
per-engine medians, the gains g_k and the decision of the fixed rule
(`retain-d1-if-budgets-pass`, `replace-d1`, or `open` while a decisive
cell is pending, needs its repeat set or has an invalid control);
`tests/durable/test_group_commit_probe.py` checks that the recorded result
is the aggregate of the samples. On atlas (2026-12-14) both decisive cells
were measured and neither workload qualifies (median gain 8.1% and 6.4%,
pipy storage-line wait 0.055% and 0.033%): D1 is not replaced, and the
verdict reads `retain-d1-if-budgets-pass`; DE45g's budgets pass since
DE45q6 (2026-12-17), which records D1 as retained. 47 of the 80 cells are
measured (DE45q2 added four, DE45q6 eleven and DE45q7 seventeen, none
qualifying). A pipy run takes about 20 s at 32
conversations and 160 s at 64 on atlas, and each injected storage delay
adds roughly 20·N² delayed reads per run, so the larger delayed cells need
quiet windows of an hour or more each. The result and its reasons are in the
[DE45 work order](specs/2026-12-09-durable-de45-slices.md#de45f-measure-group-commit-and-decide-d1).

## Budgets and acceptance (DE45g)

`scripts/durable_budget_acceptance.py` runs the DE45g cells that need no
same-host baseline and writes the receipt with one row per DE45g workload.
Count cells check counts, reads, tokens, bytes and ratios within one run;
ceiling cells check DE03d1's limits and DE27f's 5-second reads. Each `run`
is a fresh child process; it records the `src` tree, the machine, the host
load before and after, peak RSS (`wait4`), CPU and wall time, and the raw
values. Long cells (DE28f history at 16 MiB, progress, ended tasks) run
in a heavy slot:

```sh
uv run python -I scripts/durable_budget_acceptance.py cells
.venv/bin/python -I scripts/durable_budget_acceptance.py run --cell u19-idle/sqlite
heavy-slot -- timeout 3000 .venv/bin/python -I scripts/durable_budget_acceptance.py \
  run --cell progress-linearity/sqlite --timeout 2900
uv run python -I scripts/durable_budget_acceptance.py aggregate
uv run python -I scripts/durable_budget_acceptance.py check
uv run pytest -q tests/durable/test_budget_acceptance.py
```

`aggregate` recomputes every check from the raw values and the frozen
limits. A cell's status is `passed`, `failed`, or `retry-quiet` for a
ceiling cell that failed only on time while the 1-minute load was above 2;
a count failure or a failure on a quiet host stands even after a later
pass. The relative time/RSS cells stay DE45a2's: on the baseline host
(atlas), in a quiet window, run DE45a2's `measure` for each cell with the
candidate build and the candidate samples file, then `aggregate`:

```sh
heavy-slot --exclusive -- timeout 600 \
  .venv/bin/python -I scripts/durable_budget_baselines.py measure \
  --cell de27f-write-tail/sqlite/512 --build <candidate> \
  --samples tests/fixtures/durable/budget-acceptance-v1.candidate.samples.jsonl \
  --timeout 540
uv run python -I scripts/durable_budget_acceptance.py aggregate
```

A relative cell is `pending-quiet` until its baseline exists for the
cell's current workload digest and it has five quiet candidate samples of
one build on the baseline's host (samples of another host or an older
build are counted, never used); the median p95 and peak RSS of the first
five must stay within 1.25x the baseline, otherwise the cell is
`repeat-due` until a second full set of five decides. On atlas
(2026-12-14/15, candidate `4a9fc012`) 13 of the 16 cells pass,
`fanout-reopen/sqlite/32` fails both sets (DE45g-F5) and the two 16 MiB
publication cells are `pending-quiet`
([DE45q](specs/2026-12-09-durable-de45-slices.md#de45q-quiet-window-measurements-on-atlas)).
On DE45g5's build (`b2e56443`, 2026-12-15) `fanout-reopen/sqlite/32`
passes its first set (21.0 ms against 19.6 ms) and F5 is closed
([DE45q2](specs/2026-12-09-durable-de45-slices.md#de45q2-quiet-window-measurements-after-de45g5)).
DE45q6 (2026-12-16/17) passed the 16 MiB cells (Memory by its paired
repeat, 4.84 ms against 3.90 ms; SQLite 12.39 ms against 11.02 ms)
([DE45q6](specs/2026-12-09-durable-de45-slices.md#de45q6-night-quiet-window-on-atlas)).
Name the candidate by the commit whose `src` tree the checkout carries:
DE45q6 named `b2e56443` on a later main with the same `src` tree, so its
samples pool with DE45q2's. When `src` has changed, name the new commit:
the receipt pools candidate samples per cell, so cells that are already
decided keep their build (DE45q7 named `dd1809cb` for the WASI 1,000
cell after DE25e).
The decisions,
results and findings are in the
[DE45 work order](specs/2026-12-09-durable-de45-slices.md#de45g-budgets-and-acceptance).

DE45g2 revised the U18, U19 and fanout cells for its scheduler repair:
U18 also counts whole-table scans of scheduler transactions (none
allowed), U19 idle records them per size, the ended-task cell checks that
no record, edge or DE15 projection stays in the scheduler mirror and that
its cache of recently ended records stays at 64, and the fanout cell
records the mirror (records and projections) after idle and the catch-up
time. The scheduler reads its own record
mirror, the committed task graph of the Session line, in every
transaction; Storage is read only for work below an ended chain, for an
ended task a wait or an abort request names (an abort reads that task's
conversation once to tell a leaf from an owner), and by `inspect()`
([decisions](specs/2026-12-09-durable-de45-slices.md#de45g2-scheduler-repair-of-f1-and-f2)).
Opening the scheduler scans the task and conversation tables once each:
the recovery transaction's scan feeds DE15's ownership capture and the
mirror (DE45g5,
[F5 repair](specs/2026-12-09-durable-de45-slices.md#de45g5-reopen-repair-of-de45g-f5-and-the-16-mib-drift)).

DE45g3 revised the progress cells (revision 3): with the assistant
message's length cap gone (DE45g-F3, as in Pi), the generation path runs
the preregistered 1,000 and 2,000 chunks like the tool path and checks the
whole answer of every run, without the probes. A SQLite store applies a
generation partial to the committed current state it kept instead of
replaying every delta since the base
([current deltas](durable-current-deltas.md)). The generation's CPU ratio
stays above 2.5 on both backends (`retry-quiet` under load): each partial
still materializes the whole partial document, one block per 4,096
characters (DE45g-F4;
[decisions](specs/2026-12-09-durable-de45-slices.md#de45g3-generation-repair-of-f3-and-f4)).

DE45g4 added the `output-spill/memory` and `output-spill/sqlite` cells
(gap DE45g-G1): one model turn calls the durable `bash` tool on a local
environment nine times (100 lines of 64 bytes, below both spill
thresholds; exactly at the 51,200-byte and the 2,000-line threshold and
one line past each; 1 and 2 MiB of 64-byte and 16-byte lines) and a tool whose nested calls
return text around two images (100 and 960 lines of 64 bytes, 4,000
lines of 16 bytes). Per shell call the cell checks the retained window
after every chunk and the stored result against 51,200 bytes and 2,000
lines, that the call succeeds and its stored result is exactly the
window over the whole output, that it spills exactly when past a
threshold into one file holding the complete output byte for byte, the
spill's in-memory prefix, and that no spill file is open when the call
returns; per nested call it checks the caller's text, the script text and
the text blocks against the window, that the caller's and the script's
text are exactly the native bound over the whole result and that both
images stay. A Session close, and a close while a call has
spilled and still runs until signalled, leaves no spill file open, no
spill alive, no command group running or alive and nothing held. Every cap holds; DE45g-F4 is
closed as an accepted limit with the service envelope in
[deferred progress](durable-deferred-progress.md)
([decisions](specs/2026-12-09-durable-de45-slices.md#de45g4-spill-and-nested-image-caps-and-the-f4-envelope)):

```sh
uv run python -I scripts/durable_budget_acceptance.py run --cell output-spill/sqlite
```

DE45g7 added the fanout row's WASI cells `wasi-journal-reopen/sqlite/100`
and `/1000` as relative cells (DE45a2's driver, `measure` as above): one
durable `codemode` call on the installed real pinned guest makes 100 or
1,000 sequential tool calls and one more; its host SIGKILLs the guest and
then itself right after the journal holds the last result, and each of
ten timed reopens of a copy measures reopen to catch-up (`p95_s`: every
journaled result delivered once, nothing launched or admitted before) and
to the stored outcome. The 100 cell passes since DE45q6 (1.66 s against
5.74 s); the 1,000 cell is `pending-quiet` until its baseline on
`ae866625` (three of five samples since DE45q7, about two hours each) and
five quiet candidate samples are taken
([decisions and commands](specs/2026-12-09-durable-de45-slices.md#de45g7-the-wasi-journal-delivery-budget-cells)).

## DE45h reconciliation and final record

`tests/fixtures/durable/de45h-reconciliation-v1.json` reconciles the
DE45b–d receipts with P41/P42 (DE45e) and P43 (DE45f/g), the worksheet,
the bridge, `coverage.json` and the budget receipts. It also holds the
closures of the DE45h-owned gaps, the index of required negative controls
(lost field, repeated effect, post-abort write, stale head) and the open
items, each with what closes it. The
[final record](specs/2026-12-09-durable-de45-slices.md#de45h-status-and-final-record-2026-12-16)
lists the results. To check it:

```sh
uv run pytest -q tests/durable/test_de45h_reconciliation.py
uv run pytest -q tests/durable/test_de45e2_progress_cuts.py -k abort
uv run python scripts/durable_parity_inventory.py check --pi-source /Users/jochen/src/pi-mono
```

The Pi side of the full chain is the DE45b, DE45c and DE45d sections
below, run with Node v26.13.0 first on `PATH` into fresh private roots.
Check the tarball against nodejs.org's `SHASUMS256.txt` for v26.13.0
first. On macOS, resolve each root before you use it
(`scratch="$(cd "$(mktemp -d /tmp/pipy-de45b.XXXXXX)" && pwd -P)"`):
a phase's `attest()` compares the run's recorded paths exactly and
refuses `/tmp/...` against `/private/tmp/...`. To attest a phase in its
own fresh process:

```sh
uv run python -c 'import sys; from pathlib import Path; sys.path.insert(0, "scripts")
import durable_completed_comparison as m; m.attest(Path(sys.argv[1]), Path(sys.argv[2]))' \
  "$s/completed" "$s/parent"
```

The PTY modules on Linux (DE45h3) run in a container from the archived
tree, on a tmpfs: the durable store refuses an `overlay` root, and the
full `python` image has `ps`:

```sh
git archive -o pipy.tar <sha>
docker run --rm --tmpfs /tmp:rw,exec,size=6g -v "$PWD:/in:ro" \
  python@sha256:6e0ded1be251c2867fe9707635a10ba2ea53a32b34f54a5dbb5abfd173309803 sh -c '
  export HOME=/tmp/home; mkdir -p $HOME /tmp/work && tar -xf /in/pipy.tar -C /tmp/work
  cd /tmp/work && pip install -q uv==0.11.16 && uv sync --locked --all-groups
  PIPY_TEST_WORKERS=2 uv run pytest -q -n 2 -rs tests/durable/test_tui_process.py \
    tests/durable/test_cli_lifecycle.py tests/durable/test_cli_shared_io.py \
    tests/durable/test_default_entry_point_audit.py'
```
The reconciliation test fails when a P ID is missing or duplicated. It
also fails when an included bridge row is unnamed, a difference has no
source or owner, a gap is neither closed nor carried open, a deferred cell
or DE45a2 pending item is unresolved, or a control test lacks its
mutation. It refuses `LANDED` for DE45 or any P row while an open item
remains.

## DE45b audit receipt

`tests/fixtures/durable/de45b-receipt-v1.json` is the DE45b receipt for
P01–P13 and P29: the pinned Pi cases with their digests, the Pi phases with
the manifest digests they attested, the native evidence modules and their
backends, the checklist checks by test name, the preregistered cuts, bridge
rows, declared differences, deferred budget cells and findings. The
[DE45 work order](specs/2026-12-09-durable-de45-slices.md#de45b-storage-document-task-abort-and-submission-receipt)
summarizes it. To repeat the Pi side, put Node v26.13.0 first on `PATH` and
run each phase into a fresh directory under one fresh parent:

```sh
scratch="$(mktemp -d /tmp/pipy-de45b.XXXXXX)"; s="$scratch/runs"; mkdir -m 700 "$s"
pi=/Users/jochen/src/pi-mono
uv run python scripts/durable_pi_comparison.py acceptance --pi-source "$pi" --output "$s/parent"
uv run python scripts/durable_pi_comparison.py reference --pi-source "$pi" --output "$s/reference"
uv run python scripts/durable_pi_current.py reference --pi-source "$pi" --output "$s/current"
for c in kernel-memory-v1 durable-abort-v1; do
  uv run python scripts/durable_pi_comparison.py compare \
    "tests/fixtures/durable/$c.json" "$s/reference/$c/trace.json"
done
uv run python scripts/durable_storage_comparison.py run --acceptance "$s/parent" --output "$s/a1"
uv run python scripts/durable_memory_comparison.py run --acceptance "$s/parent" --output "$s/tables"
uv run python scripts/durable_session_guard_comparison.py run --acceptance "$s/parent" --output "$s/guard"
uv run python scripts/durable_session_commit_comparison.py run --acceptance "$s/parent" --output "$s/commit"
uv run python scripts/durable_sqlite_comparison.py run --acceptance "$s/parent" --output "$s/sqlite"
uv run python scripts/durable_documents_comparison.py run --acceptance "$s/parent" \
  --sqlite "$s/sqlite" --output "$s/documents"
uv run python scripts/durable_session_checkpoints_comparison.py run --acceptance "$s/parent" \
  --sqlite "$s/sqlite" --output "$s/checkpoints"
for p in task_creation task_runtime definition_publication orphan_failed_migration \
  restart_policy_live ordinary_owned_live migration; do
  uv run python "scripts/durable_${p}_comparison.py" run --acceptance "$s/parent" --output "$s/$p"
done
uv run python scripts/durable_storage_jsonl_comparison.py --reference "$s/current" \
  --output "$s/storage_jsonl"
uv run python scripts/durable_parity_inventory.py check --pi-source "$pi"
```

The memory, guard and commit phases are followed by their `compare`
commands as in the sections above. The native side is ordinary pytest over
the receipt's modules; the cut and receipt tests are

```sh
uv run pytest -q tests/durable/test_de45b_submission_cuts.py \
  tests/durable/test_de45b_receipt.py
```

`test_de45b_submission_cuts.py` kills a product writer at the
preregistered admission cuts on SQLite and portable JSONL and compares a
fresh writer's first recovery with a fresh reader's second reopen.
`test_de45b_receipt.py` checks the receipt against
`parity-inventory-v1.json` and the repository.

## DE45c audit receipt

`tests/fixtures/durable/de45c-receipt-v1.json` is the DE45c receipt for
P14–P26 and P30–P32, in the shape of the DE45b receipt above. It adds a
verdict `open` with owned gaps, the Pi phases that exited 2 with their
finding, the offline wire inventory bound to `provider_checkpoint.FAMILIES`
(the eight preregistered comparisons, every family's offline tests, actual
wire attempts and possible charges) and the pending live path. The
[DE45 work order](specs/2026-12-09-durable-de45-slices.md#de45c-provider-tool-agent-wire-ownership-fork-and-compaction-receipt)
summarizes it. To repeat the Pi side, put Node v26.13.0 first on `PATH` and
run each phase into a fresh directory under one fresh parent:

```sh
scratch="$(mktemp -d /tmp/pipy-de45c.XXXXXX)"; s="$scratch/runs"; mkdir -m 700 "$s"
pi=/Users/jochen/src/pi-mono
uv run python scripts/durable_pi_comparison.py acceptance --pi-source "$pi" --output "$s/parent"
uv run python scripts/durable_pi_comparison.py reference --pi-source "$pi" --output "$s/reference"
uv run python scripts/durable_pi_current.py reference --pi-source "$pi" --output "$s/current"
for c in context-heads-v1 tool-recovery-v1 harness-round-v1 env-conformance-v1 \
  kernel-memory-v1 durable-abort-v1; do
  uv run python scripts/durable_pi_comparison.py compare \
    "tests/fixtures/durable/$c.json" "$s/reference/$c/trace.json"
done
for p in checkpoint generation tool interrupted details headless reporting \
  definition_publication; do
  uv run python "scripts/durable_${p}_comparison.py" run --acceptance "$s/parent" --output "$s/$p"
done
uv run python scripts/durable_env_conformance_comparison.py --reference "$s/current" \
  --output "$s/env_conformance"
uv run python scripts/durable_parity_inventory.py check --pi-source "$pi"
```

On the audited base the details, headless and reporting phases exit 2
(finding DE45c-F1); DE45c-R1 repaired their harnesses, and on the repaired
revision every command exits 0. The native side is
ordinary pytest over the receipt's modules; the new tests are

```sh
uv run pytest -q tests/durable/test_de45c_effect_cuts.py \
  tests/durable/test_de45c_fork_usage.py tests/durable/test_de45c_receipt.py
```

`test_de45c_effect_cuts.py` kills a task writer right after the
effect-intent commit, right after the external call and right after the
stored receipt on SQLite and portable JSONL, and compares a fresh writer's
recovery with a fresh reader's reopen. `test_de45c_fork_usage.py` replays
Pi's fork-usage observations natively. `test_de45c_receipt.py` checks the
receipt against `parity-inventory-v1.json` and the repository.

## DE45d audit receipt

`tests/fixtures/durable/de45d-receipt-v1.json` is the DE45d receipt for
P27, P28 and P33–P40, in the shape of the DE45c receipt above. A row ends
as `holds`, `holds-with-declared-differences` or `fails` with a named
limit and owner. The receipt adds:

- the preregistered `wasi-journal` cut points with what each observed;
- the privacy matrix: the four inspections (DB/WAL, attachments, spill,
  staging permissions) and the twelve sentinel/target pairs (secret, prompt
  and output against reports, telemetry, workflow events and evidence
  artifacts), each with its tests.

The [DE45 work order](specs/2026-12-09-durable-de45-slices.md#de45d-environment-tool-search-code-mode-view-and-telemetry-receipt)
summarizes it.

To repeat the Pi side, put Node v26.13.0 first on `PATH` and run each phase
into a fresh directory under one fresh parent:

```sh
scratch="$(mktemp -d /tmp/pipy-de45d.XXXXXX)"; s="$scratch/runs"; mkdir -m 700 "$s"
pi=/Users/jochen/src/pi-mono
uv run python scripts/durable_pi_comparison.py acceptance --pi-source "$pi" --output "$s/parent"
uv run python scripts/durable_pi_comparison.py reference --pi-source "$pi" --output "$s/reference"
uv run python scripts/durable_pi_current.py reference --pi-source "$pi" --output "$s/current"
uv run python scripts/durable_pi_comparison.py compare \
  tests/fixtures/durable/env-conformance-v1.json "$s/reference/env-conformance-v1/trace.json"
for p in completed reporting; do
  uv run python "scripts/durable_${p}_comparison.py" run --acceptance "$s/parent" --output "$s/$p"
done
uv run python scripts/durable_env_line_scan_comparison.py --pi-source "$pi" --output "$s/env_line_scan"
for p in env_conformance coding_tools tool_search codemode_output codemode_models; do
  uv run python "scripts/durable_${p}_comparison.py" --reference "$s/current" --output "$s/$p"
done
uv run python scripts/durable_telemetry_comparison.py --reference "$s/reference" \
  --output "$s/telemetry"
uv run python scripts/durable_parity_inventory.py check --pi-source "$pi"
```

The completed and reporting runs are attested again with their module's
`attest()` in fresh processes, as above. DE45h4 attested every phase of the
three chains that has an `attest()` (eight in DE45b, eight in DE45c, two in
DE45d).

The native side is ordinary pytest over the receipt's modules. The new tests
are:

```sh
uv run pytest -q tests/durable/test_de45d_wasi_journal_cuts.py \
  tests/durable/test_de45d_privacy_sentinels.py \
  tests/durable/test_de45d_codemode_describe.py tests/durable/test_de45d_receipt.py
```

- `test_de45d_wasi_journal_cuts.py` needs the installed code mode runtime.
  It kills a code mode writer on SQLite at each `wasi-journal` point (the
  child signals, the parent sends SIGKILL). Two fresh readers compare the
  cut state. A fresh writer recovers, and a fresh reader compares what it
  stored. Both must equal an uninterrupted run, each tool once, and the
  test records the `pi.durable.replay` events.
- `test_de45d_privacy_sentinels.py` plants synthetic secret, prompt and
  output strings in a headless CLI run and in a product turn. It checks the
  file modes, the store bytes in raw, hex and base64 form, the reports,
  every other file, a spill file and the committed evidence.
- `test_de45d_codemode_describe.py` ports the two remaining
  `codemode-describe.test.ts` cases.
- `test_de45d_receipt.py` checks the receipt against
  `parity-inventory-v1.json` and the repository.


## Portable JSONL conformance and ownership (DE40c)

The Storage contract runs against Memory, SQLite and JSONL, with additional
SQLite and JSONL runs that close and reopen the store after every commit
call. JSONL replay restores committed records, document history and the
next commit sequence. An ID minted without a corresponding stored record
may be minted again after reopen.

A seeded 201-call workload checks receipts, refusals, paginated scans,
record lookups and retained document points against Memory, including
after randomly reopening each file store. The ownership matrix checks
private modes, path aliases, refused entries and process lifetime. Two
creators may both pass the initial directory check. Each repeats it under
the lock, so the loser leaves the winner's marker, sidecars and lock
diagnostic intact. [DE40c acceptance](specs/2026-12-08-durable-de40-slices.md#de40c-acceptance)

## Portable JSONL process-crash evidence (DE40d)

A fresh owner reads the complete commit markers left by a killed process.
If the process dies after the marker append and before the first receipt,
the whole call can already be visible. If a marker append tears between
batches, only batches with complete marker lines survive. Opening removes
torn and unconfirmed tails and retries pending reclamation. A complete
marker whose required sidecar record is missing raises `JsonlCorruptionError`.

`tests/durable/test_jsonl_crash.py` compares the reopened state with Memory
and the recovered files with the bytes of an uninterrupted call. It kills
real children at publication and reclamation boundaries under both fsync
settings and checks each byte offset separately. The Session and scheduler
restart cases also run on SQLite and JSONL, including the cut before a
Session receives its durable sequence and the restart-limit fault after
repeated process loss. These tests exercise the process-crash guarantees in
[DE40 decision 8](specs/2026-12-08-durable-de40-slices.md#design-decisions).

## Portable JSONL comparison with Pi (DE40e)

Phase `storage-jsonl-v1` attests the Pi side over a
[current reference](#the-current-reference-pi-1120):
`scripts/durable_storage_jsonl_comparison.py` reruns Pi's `JsonlStorage`
over the cases of `scripts/durable_reference/jsonl_storage_cases.py` (Pi
`jsonl-storage.test.ts`'s publication, recovery and batch cases as steps,
DE40's decision 16 task histories and decision 3 values, one corrupt line
per parser message) in fresh directories and over the directories native
wrote (`storage-jsonl-v1.native.json`), and compares the output with
`storage-jsonl-v1.expected.json` (0 equal, 1 mismatch, 2 invalid). The
manifest pins Pi's `storage/jsonl/*.ts`, `storage/memory.ts`,
`testing/storage-conformance.ts`, `test/jsonl-storage.test.ts` and their
support modules, and the native closure. The pytest files of the closure
compare native with Pi both ways: file bytes, operation order, outcomes and
reads, with the declared differences of
`storage-jsonl-v1.declared.json`. The capture ran on Node 26.13.0 from the
official `node-v26.13.0-darwin-arm64.tar.gz` (SHA-256
`d38bd5e5a2ddce6bbb5ce45e46e208337da4d51fffe611e567fd32073d6439f6`,
checked against `SHASUMS256.txt`), first on `PATH`. The behaviour, the
durability claims and the full list of differences are in
[portable JSONL storage](durable-storage-jsonl.md#comparison-with-pi-storage-jsonl-v1);
[DE40e acceptance](specs/2026-12-08-durable-de40-slices.md#de40e-acceptance).

## Telemetry comparison (DE39f)

Phase `telemetry-v1` attests the Pi side:
`scripts/durable_telemetry_comparison.py` takes a reference run whose
evidence is regular files without links and whose snapshot holds only
regular files its inventories list and links that stay inside it, checks the manifest's pinned sources and every listed file at
its digest, then lets the parent's `attest_reference` verify the run (the
installed dependencies are trusted as that run's `npm ci` output); it
copies the recording setup file
`scripts/durable_reference/telemetry_setup.ts` and its Vitest config into
its snapshot, runs Pi durable's own
`harness-telemetry.test.ts`, `harness-telemetry-options.test.ts` and
`harness-reports.test.ts` with the faux provider (every test must pass and
record exactly one line under its file and title: its in-memory recorders'
spans and measurements and the reports its Harness received, each
exception as its class name), removes the
copies, normalizes each test with
`scripts/durable_reference/telemetry_values.py` and compares the result
with `tests/fixtures/durable/telemetry-v1.expected.json` (0 equal,
1 mismatch, 2 invalid):

```sh
uv run python scripts/durable_telemetry_comparison.py \
  --reference /path/to/verified-reference --output /path/to/new-dir
```

Normalization: `pi.ai.*` spans and measurements are removed and counted;
record IDs become `<namespace>#<n>` in first-seen order; a span's parent
and links name the related span by its descriptor (name and start
attributes, numbered in start order when spans share one, the number also
in the span's own fact); durations and carriers are dropped; measurements
are summed per name and labels (histograms: count); an `onWake` report counts once,
since how often a failing wake is offered again depends on timing. The
manifest pins Pi's `harness/telemetry.ts`, `harness.ts`, `submissions.ts`,
`scheduler.ts`, `tool.ts`, `types.ts`, `session/session.ts`, pi-telemetry's
`src/`, the three test files, their support modules and Vitest configs, and
the native closure. `tests/durable/test_telemetry_comparison.py` runs each
case's steps natively (`tests/durable/telemetry_comparison_native.py`) on
Memory and SQLite (Pi's tests run on the storage they open, MemoryStorage)
and requires exactly the per-case difference of
`telemetry-v1.declared.json`, both sides' values pinned and each named;
one case is equal, and Pi's codemode journal case is observed natively
by `tests/durable/test_de45d_wasi_journal_cuts.py` (DE45d). The
capture ran on Node 26.13.0 from the official
`node-v26.13.0-darwin-arm64.tar.gz`, first on `PATH`. The differences are
listed in [durable telemetry](durable-telemetry.md#differences-from-pi);
[DE39f acceptance](specs/2026-12-08-durable-de39-slices.md#de39f-acceptance).
