# Durable generation (DE07)

Implemented against delivered DE06b `69812fa5`. This private native
generation definition uses the existing Session line, canonical envelopes and
provider construction/auth owners. It does not activate a product or CLI path.

Preparation reads a supported committed conversation cutoff, freezes its exact
request and advertised tools, and establishes the conversation's durable provider
session identity before transport. Saved construction semantics and pricing win
current defaults. Identity defaults are the explicit narrow exception described
below: current host identity fills only omitted saved request fields at transport. Recovery from request uses that committed request; recovery
from a response receipt performs only settlement. A request interrupted before
its receipt may have been paid. Recovery charges the attempt against the retry
budget before another dispatch. Stored stream deltas survive as an aborted
assistant entry; partials commit deferred and throttled, so a crash loses the
unstored window ([deferred progress](durable-deferred-progress.md)). [Attempt recovery and settings](durable-sleep-retry.md#native-provider-settings-and-recovery)

Provider work runs outside the Session line. A durable-only executor retains its
real provider threads; the phase finalizer joins actual wrapper and worker
lifetimes before the existing lifecycle can close storage or release its lock.
Cancellation or a bounded legacy executor join cannot release ownership. Close
may remain pending for a noncooperating transport.

The executor uses the existing caller-managed allowance of one logical attempt.
`retry_policy=None` would invoke Codex's standalone retry loop, so prepared ports
must receive `ProviderAttemptAllowance(1, 1)` through the existing executor seam.
This does not claim one wire connection: adapter-owned transport fallback can
still reconnect within that attempt. The durable driver owns the retry budget and backoff.

The response receipt retains the original outcome, request and completed rich
assistant in canonical arenas. The assistant records the thinking level its
request asked for (`thinking_level`, U50) beside the level the provider used
([codec V4](durable-canonical-codec.md#v4-requested-thinking-level)). One settlement commits assistant, saved-price
usage exactly once, actual owned ToolTasks or unavailable-call results, ordered
round state and terminal/waiting generation state. Completed observations come
only from committed Session publications. No legacy state-first projection or
independent JSONL writer participates.

Default rounds atomically admit **all** offered calls as real `pi.tool` version2
tasks with `{kind: "model", assistant, callId}` and the generation as owner.
This matches pinned Pi's default admission, independently of DE08's sequential
execution limit. Explicit sequential-round policy has different staged admission
upstream and is unsupported here. TaskTx adds only current-conversation reads
and current-owner child creation. Waiting admission is restricted to the actual
new generation children and `allSettled`; terminal live-child refusal remains.

The original DE07 admission token holds rounds without execution. Registering
[DE08's real tool definition](durable-tools.md) enables direct owned-leaf
eligibility, tool intent/result/safety, captured-parent wait reconciliation on
the Session line and fresh-request generation continuation. DE15 still
owns general graph/wait/cycle/completing/background semantics. Retries and deferred
handles use DE17, deferred partial commits DE26, and product projection DE09–12.
All original DE07/P15/P16/P17/P19 acceptance remains; all43 parity rows are OPEN.

Required evidence includes real Memory/SQLite/reopen, process death and ack/fault
cuts around request/receipt/settlement, independently counted effects and
commit-before-observer, atomic child rollback, rich data/pricing fidelity and a
held real provider worker proving lock ownership through close. The
[acceptance ledger](specs/2026-10-19-durable-execution-evidence.md#de07-generation-acceptance)
records executed evidence; final delivery requires all mandatory review,
full-check, platform and reference gates.

## Private interface and recovery

`define_generation(spec, auth_path=..., env=..., ...)` captures fixed native
construction inputs and returns the ordinary `pi.generation` version1 Task.
Create it through Session Tx with `encode_canonical(request_snapshot)` as input.
The seed supplies supported request policy fields. Preparation replaces history
with the conversation's derived context at its newest entry, which is the
recorded cutoff (DE20c). That context applies the newest head marker (including
the heads DE19b boundaries write): the request holds the marker and the later
entries from its head on, and drops a tool result whose call lies before that
range (Pi `selectActive` and `orderToolResults`). It also applies edits,
excluded stop reasons, call-order tool results and synthesized missing results.
Application entries contribute their model messages.
`pi.system` messages become anchored request system messages. Their replay
replaces the seed's system prompt. A
transcript that a provider would reject fails before any provider call.
`message_entry(dto)` encodes user, assistant, tool-result and system model
entries. [Context](durable-context.md#generation-requests-de20c) Deferred response polling uses the private binding captured with the provider profile. Sequential-round controls and caller-supplied provider factories remain outside preparation.

The conversation's first provider ID is generated durably. A supplied session
ID must already match that conversation's persisted winner; callers cannot give
two new conversations the same cache identity. The original cache-retention
field, including None, remains intact; saved effective adapter defaults are
separate. Private material allocation uses the durable memo winner. If preparation
was interrupted after protecting material but before request adoption, a changed
binding refuses instead of overwriting that immutable material.

`request` reconstructs from the committed envelope and rechecks the current
running checkpoint/abort gate before transport. `settle` decodes the stored
outcome and receipt document without credentials. The original response/request
remain on the committed assistant entry after task-scoped receipt retirement.
Completed usage is calculated with the saved rates/tiers, including cache1h and
reasoning. An OpenRouter model's answer that carries complete usage
accounting replaces the catalog total with the billed amount and marks it
`totalFromProvider` (pi-ai `applyOpenRouterReportedCost`, U61, DE45c-R2):
on the stored answer (canonical codec V5), in Pi's session JSON and in
`pi.usage`, where a key keeps the flag of its first record while later
records add to its total, as Pi's `addUsage` does. A billed amount above
2^53 dollars is not kept (Pi has no bound), so every sum stays finite. The conversation ledger couples each request settlement to its entry
and adds its spend once, including failed completed responses. This is the
bounded generation ledger, not the full partial/tool/compaction/fork sums of
later slices.

`settle` builds the assistant the same way the loop's pure turn kernel does
(`settle_provider_result` in `native/agent/turn.py`), but from its own copy
until DE22/DE25 switch the generation onto the kernel. The kernel-equivalence
test (`tests/durable/test_generation_kernel_equivalence.py`) runs real
generations and the kernel on the same committed provider outcome and requires
equal assistant entries and admissions for a text answer, one and two offered
calls, and a failed provider response. It names the cells where the durable
round lacks the loop's behaviour today: no tool budget (a call over it still
runs; DE25), an unoffered call gets the durable `tool_unavailable` result
instead of the loop's `Tool <name> not found` (DE25), and no tool policy result
transform (DE22).

Tool round admission records every real child in call order and each unavailable
call's actual result entry. The runtime verifies its newly staged assistant and
all offered call inputs, exact owner/conversation/version, complete wait list and
retained receipt before admitting waiting. ToolTask has its actual version2
initializer and no executable phases yet; there is no success/no-op placeholder.
Owned children dispatch only with the explicit [DE08 tool definition](durable-tools.md);
the original admission token remains non-executable.

The comparison phase `generation-b-v1` runs actual pinned Harness generation,
transactions, usage and atomic admission on SQLite, using the fixed streamSimple
provider-fixture seam from pinned generation tests. Actual pi-ai calculateCost
prices that declared response. It compares only completed admission, identity,
usage/model ledger equality, actual close reason and explicit terminal-answer
resume/retention views with native
Memory/SQLite/reopen. IDs become explicit relation checks, and raw source/native
records are retained. It does not label native process or held-thread probes as
Pi observations, nor claim reference Memory execution in this child phase.


The paired answer case explicitly resumes terminal work and waits for actual
scheduler idle/drain before measuring retained state and calls. SQLite/reopen
use a new owner, so that drain follows explicit resume. Memory calls resume on
the current owner and observes a post-terminal empty drain; the prior terminal
notification may cause that drain, so it does not establish resume causation.
The tool case
stops at admission and opens without resume because its execution/wake behavior
belongs to DE08. Intermediate receipt recovery is proved by native real
crash/acknowledgement tests, not claimed as a paired Pi receipt checkpoint.
Successful close is observed through each actual owner's close reason; held
provider-thread/finalizer safety remains native executable evidence.

## Restart-limit endings (R15-2b)

A generation cut off the owner's restart limit times in a row, without
committed progress, does not run its phase again: `prepare`, `request` and
`tools` check the count when they start and fail the task with
`The generation was interrupted N times in a row in its <phase> phase` and
error detail `{"reason": "restart_limit"}`, sending no further request. This
is the native form of release 1.5's run failure `restart_limit`; without a
native `pi.live` run or input records, DE19 owns the run failure and the
inputs' `unanswered` settlement. A `request` that was in flight at host death
consumes one attempt below the limit. The current retry policy determines its next deadline or interrupted ending.
`settle` commits only what its receipt holds, so it settles that outcome even
at the limit. See [restart limits](durable-restart-parking.md#built-in-restart-limit-endings-r15-2b).

## Request snapshot retention debt (DE27/28)

Each settled assistant entry currently retains its exact request snapshot,
including the history through its cutoff. Across many generations this duplicates
message history and produces quadratic storage growth. This is an explicit
limitation of the unactivated private foundation, accepted for DE07 rather than
changing the persisted fidelity/authorization contract during evidence repair.
DE27/28 must replace or bound this representation with a versioned format and
migration/retention rule, preserving exact cutoff/tool authorization and terminal
inspection without credentials. Their acceptance must include multi-generation
stored-byte growth tests and retained-old-format recovery. Full-feature
acceptance must resolve this debt or record an explicit justified storage budget;
it cannot disappear merely because DE07 is complete.


DE08 preserves each closed round's committed slot order for later context reads,
including unavailable results physically written before other calls complete.
Every new prepare has a distinct seed/request/attempt and per-request material
memo; recovered request/receipt phases keep their original identity. Native
currently advances its same parent, whereas pinned Pi creates a successor
generation task. [The bounded graph difference](durable-tools.md#logical-round-and-graph-boundary)
remains with DE15/28 before full exposed ownership/graph parity is accepted.

[DE09 completed snapshots](durable-completed-projection.md) expose settled
assistant/provider outcome payloads and committed usage without reconstructing
current credentials or repricing. Outward DTOs exclude original saved requests,
settings and private material pointers. Whole generation terminal outcomes and
logical closed rounds remain distinct; waiting/pending control holds are not
reported as completed parents. The [DE11 async product factory](durable-product-session.md) composes this boundary; CLI activation remains DE12.

## Inspection and explicit new generation attempts (DE10)

Factories capture finite private support metadata once, separate from live
handlers/auth/material. [Inspection](durable-inspection.md) may compare known
provider/model/API and format fit without reconstructing a provider. Saved
thinking/options/pricing stay authoritative for an existing prepared request;
changed defaults do not reprice or rewrite it. Actual reconstruction still checks
private target/environment/cache/header semantics and live credentials before
effects. A `!command` header counts by its command, which runs again for each
request; its output is neither compared nor stored. Material availability is not probed merely to inspect.

An explicit operator retry supports only eligible ownerless failed/faulted/
aborted terminal generation with no live descendants and a new canonical seed.
It admits fresh request/attempt identity without changing the old terminal row.
Pending blocked terminate is not retryable. Product activation,
full graphs/controls and request-history/publication budgets keep their later
owners; this does not close the Pi successor-task/native same-parent difference.


The opt-in [DE11 async product session](durable-product-session.md) now composes
this existing native authority. It admits one input atomically, executes only
on explicit resume, and closes through actual Session ownership. Python
activation does not activate the CLI or change legacy defaults. Full private
target binding still occurs at first prepare; CLI/live and pre-prepare P16
acceptance remain DE12. Broader parity obligations remain OPEN.

## Request identity defaults

The generation driver captures an immutable optional host `identity`. After
provider/model/material reconstruction, current-frame validation and cancellation
observation, the outgoing request merges exact Pi Harness attribution, current
host profile identity, then the saved request override. Only UNSET fields are
skipped; attribution-null clears and empty values stay explicit. The original
snapshot remains the receipt/next-round seed. Thus cold current defaults cannot
replace a saved override or authorize an effect. Saved receipts and C2 matching
winner/nonce replay remain provider-free. See [native client identity](client-identity.md)
for V3 compatibility, concrete header precedence and the separate QA boundary.

## Images in requests

Each dispatch sends tool result images as the ordinary loop does, and a
user message's stored images in every request whose history holds it, as
Pi does (below; the ordinary loop sends its `@image:` attachments with a
turn's first request only). `block_images` (the
host's `images.blockImages`, an input of `define_generation` and
`DurableProviderProfile`) is a bool or a getter such as
`SettingsManager.get_block_images`, read once per dispatch and per deferred
poll as the ordinary loop reads the setting per request; a getter that fails
or returns no bool faults the generation as incompatible before anything is
sent, after cancelling an outstanding deferred job. When set,
every tool result image becomes
`Image reading is disabled.` (consecutive ones once, Pi
`convertToLlmWithBlockImages`) before the `beforeProviderRequest` hooks run,
and a seed's `@image` attachments are not sent: the latest user message gains
that line instead. For a model whose catalog row has no `image` input, each
run of tool result images becomes one
`(tool image omitted: model does not support images)` text in its place (Pi
`transformMessages`), before the hooks and again in the request they leave. The committed entries,
the frozen request and its next-round seed keep their images, as Pi stores
them, so a recovered dispatch applies the setting current at its dispatch.
The headless CLI (`pipy durable start/resume`, `tui` and `rpc`) passes the
workspace's settings getter: global settings, plus the project's when the
saved trust or `defaultProjectTrust` admits it (headless, nothing asks).
A user message's images (a durable RPC input, DE44n) are part of the
message in every request's history, as Pi sends them (DE44o): each
adapter renders them after the message's text, with `images.blockImages`
the message's text gains the line `Image reading is disabled.` instead,
and for a model without `image` input the line
`(image omitted: model does not support images)` (Pi
`downgradeUnsupportedImages`, one line for the message's images). A
seed's explicit `attachments` ride its first round only, as the ordinary
loop sends a turn's `@image:` images; a next round's seed carries none. Image input is read from
the `input` of the spec the definition or profile is given: a hand-built
`NativeModelSpec` defaults to `("text",)`, so it must declare
`("text", "image")` to send tool result images, where the ordinary loop
sends them to a model without a catalog row.

## Input references (DE44t)

On the ordinary durable routes (SDK, print, JSON, RPC and the terminal) an
input's `@path` and `@image:` references resolve as the ordinary loop
resolves an accepted prompt's: the same resolvers and limits (ten files,
64 KiB of excerpts, Pi's 2000-line / 50 KB read truncation; four images,
5 MiB each, 16 MiB together), and a missing, unreadable or over-budget
reference is skipped with the ordinary `pipy: @… reference skipped: …`
line (stderr; the terminal's notices; the SDK's `diagnostic_sink`). A
resource expansion reads no reference, as the ordinary resource turn.

- **What is stored.** The user message keeps the typed text. When a file
  loaded, the text with its bounded excerpts (the ordinary
  `augmented_prompt`) is a private `pipy.reference` document keyed by the
  submission, written in the admission's commit (`provider_text` of
  `submit`, `steer` and `follow_up`); a known request's resend keeps what
  its admission stored. `@image:` images are stored user images, as an RPC
  input's `images` (DE44n).
- **What is sent.** Each request of the run the input is placed in (its
  first request, tool rounds, a retried request, a recovered or reopened
  one) sends that text in place of the stored message, as the ordinary
  loop rewrites its accepted message for every request of the turn. A
  later run sends the typed text, as the ordinary loop and Pi (whose
  prompt `@` only completes a path) do. A request is derived from the
  stored record, so a kill after the admission sends the excerpt read at
  admission once, whatever the file holds by then.
- **Who sees it.** Only generation reads the record (and the request
  checkpoint it freezes). Events, `get_messages`, `get_entries`,
  `get_tree` and completed views show the typed text; inspection, reports
  and telemetry carry no content (DE39). A fork or clone copies the context, not the record (`fork:
  "initial"`); the source is idle, so its run is over and nothing it would
  send is lost. Reverse migration writes the typed text, which is what
  the ordinary session file stores.
