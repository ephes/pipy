# Compaction

Compaction reduces the provider-visible context for long sessions while keeping
the native session tree durable and navigable.

## What compaction does

Pipy combines a deterministic safe cut with a provider-generated summary:

1. It cuts history at user-turn boundaries or between complete tool cycles, so
   tool results are not orphaned from the assistant calls that produced them.
2. It keeps recent user-turn groups, or the accepted user and newest complete
   tool cycle under known-limit pressure, verbatim for the next provider request.
3. It asks the current provider to summarize the removed messages together
   with any previous summary, preserving goals, constraints, decisions, files,
   verified results and unfinished work. Like Pi's `serializeConversation`, each
   tool result in the summary input is cut to its first 2000 characters plus
   `[... N more characters truncated]`. Stopped partial text is quoted in
   chronological labelled `[Assistant]` data, marked unfinished and with its
   `stop_reason=aborted` or `error`; its thinking and unexecuted call payloads are omitted. Bounded attempted-file
   metadata can include partial paths recovered from unexecuted stopped intents;
   it explicitly warns that effects may never have executed and paths may be partial.
   At the canonical message cap, stopped text is split into at most two consecutive
   labelled data messages without loss; all framing still counts toward preflight.
   The stopped assistant itself remains excluded from ordinary replay. Other
   messages are sent unchanged.
   Branch summaries use the same rule. If normal compaction summary preflight
   fails, pipy tries bounded incomplete excerpts as described below; branch
   summaries retain their existing behavior. The request has no tools or attachments
   and excludes request-only overlays. Its text is private and does not stream
   into the transcript. Every provider may retry a failure Pi's classifier
   treats as transient (see [Retries](providers.md#retries)) using the retry
   policy captured for this summary operation;
   the cut, request, headers, and budget preflight are not repeated.
4. After checking that the captured context is still current, it replaces the
   older groups with the combined summary in the system prompt.
5. It appends a `compaction` entry to the native session JSONL file using the
   exact first retained entry resolved before generation or live acceptance.
   When an automatic cut keeps only the new prompt, whose entry is written after
   the compaction, the entry stores its own id as the first kept entry (Pi's
   `firstKeptEntryId ?? id`): nothing before it is kept. Otherwise a durable
   session refuses a cut whose retained entry cannot be resolved.
   If that mismatch persists, the automatic threshold check can report the
   refusal again on later requests; it leaves live context unchanged.

The native session file still contains the full transcript entries that were
written before compaction. Compaction changes what future provider requests see;
it does not rewrite the append-only session file.

## Manual compaction

Run compaction from the interactive session:

```text
/compact
```

If there is not enough history to compact, pipy reports that there is nothing to
compact. Otherwise the terminal UI shows Pi's
`Compacting context... (escape to cancel)` loader while the summary request
runs (`Auto-compacting...` for automatic compaction), then redraws the chat like Pi's `compaction_end`
handler: the scrollback is cleared, the kept messages are drawn again, and the
`[compaction]` row follows them (`Compacted from N tokens`, Ctrl+O shows the
summary). N is Pi's context estimate before the cut: the last completed
assistant message's usage plus a four-characters-per-token estimate of later
messages. After an earlier compaction, pipy estimates the whole context (system
message, summary and messages) because it does not record which messages
followed that compaction; Pi still trusts usage recorded after it. Automatic compaction redraws the same way; because pipy compacts
before sending a prompt, the prompt being sent is drawn after the kept messages.
The plain (non-terminal) REPL prints how many earlier exchange groups were
dropped from provider-visible context and how many recent groups were kept;
`--print`, `--mode json` and `--mode rpc` write nothing for a completed
compaction (JSON and RPC carry `compaction_start`/`compaction_end`). Failures and
cancellations are still reported.

Generation failure or cancellation leaves the existing context intact. Escape or
Ctrl-C can cancel summary work in the terminal. A successful summary is published
only if its captured context remains current. Manual stale work reports refusal;
automatic stale work closes the session through the guarded-run exception path
rather than allowing the older run to overwrite newer context. This conservative
stop also applies to extension writes during automatic summarization that only
add a custom message, change a label, or rename the session: those tree changes
invalidate the captured summary even if provider history is unchanged. The
extension write remains accepted; the session closes without publishing the
summary. A refused reload publication window has the same effect.

Managed summary retries capture the same bounded attempt/delay settings as
ordinary requests once for every provider, without jitter. Settings changes apply
to a later request. Prepared handles and frozen requests, header hooks and budget
preflight stay fixed across retries. Pi's classifier permits retry after private
progress, partial payload and usage. Each reissue validates the original full
summary witness after status observers and before provider invocation; exhausted,
cancelled or stale generation accepts no summary.

Private text, thinking, deltas, tools and usage stay suppressed. Existing
CodingSession JSON/RPC automation observers and TUI loaders receive only dedicated
summarization_retry_scheduled, summarization_retry_attempt_start and
summarization_retry_finished statuses with bounded source, reissue counts, delay
and outcome; failures use fixed generic text. These bypass assistant lifecycle,
extension hooks, workflow archives and durable event persistence. Branch summaries
share this execution policy while retaining separate guarded acceptance. Retry
sequence success describes provider execution, not accepted/persisted summary
state. A later stale witness or append failure does not rewrite that status.
Canonical ProductSession SDK subscriptions receive no auxiliary status events.
Ordinary abort_retry is a no-op during summary work; generic abort/Escape retains
existing auxiliary cancellation.

Manual `/compact` has no later agent-run settlement. When the command completes,
queued steering and follow-up messages become deliverable through the ordinary
input queue, including after a failed, stale or provider-cancelled summary.
Steering Enter cancels the summary and runs steering before follow-up; a local
command runs locally before pending prompts. Escape or Ctrl-C instead restores
pending text to the editor for editing and explicit submission. A persistence
exception still escapes after acceptance without settlement or recovery.

Only the bare `/compact` command is currently accepted. A trailing prompt such
as `/compact summarize decisions` is rejected as an unhandled command rather
than used as custom compaction instructions. The current implementation uses
pipy's built-in semantic-summary instructions.

## Automatic compaction in durable sessions

New sessions are durable, in print, JSON and RPC mode, in the terminal and
through the SDK. Before each request pipy estimates its context. Above the
model's context window (or the lower `compaction.contextWindow`) less
`compaction.reserveTokens`, it first asks the model for a summary of everything
but about the last `compaction.keepRecentTokens` tokens, then sends the request
on the summary and those recent messages. A request the provider refuses as too
long is summarized and sent again once. Each summary is one more paid request.

- **Nothing is deleted.** The session file keeps every message; only what the
  next requests send changes.
- **A failed summary does not stop the session.** The request goes out with the
  full history, and a line says that the compaction failed (print and JSON mode
  on stderr). A request that then no longer fits the window fails with
  `model_error`; the session stays usable.
- **At most three attempts in a row.** After three failed automatic summaries
  none is tried again in that session, also after it is reopened, until a
  `/compact` in the terminal (or RPC `compact`) succeeds. Within one attempt,
  temporary provider errors are retried as `retry.*` says.
- **Switching it off.** Set `compaction.enabled` to `false`; `/compact` still
  works. `/reload` applies a changed setting, and RPC `set_auto_compaction`
  decides for its session and the ones `new_session`, `fork` and `clone` start
  from it.
- **Small context windows.** Nothing is cut while the history holds less than
  `compaction.keepRecentTokens`. For a model with a window below about 32,000
  tokens, lower that setting (and `compaction.reserveTokens`).

The next two sections describe legacy JSONL sessions. The design is in
[durable compaction](durable-compaction.md).

## Automatic compaction

Automatic compaction is enabled by default. With a declared model window or
explicit `compaction.contextWindow` ceiling, the session estimates the assembled
request before ordinary hooks and may attempt one semantic summary under pressure,
first retaining the latest whole user group and then, if needed, only its accepted
user and newest complete tool cycle. Known limits replace message/byte triggering:
long history below estimated pressure does not compact. Unknown limits without a
ceiling retain the legacy 40-message/48-KiB trigger and two recent groups.
Extension `deliverAs=nextTurn` context is a detached, identity-anchored
request overlay: every provider iteration of exactly the next accepted run sees
it immediately after that run's real user message. Automatic compaction continues
to operate on the durable history during that run, while the overlay stays out of
the canonical run result, additional product `MessageEntry` records, and the
metadata-only archive. The original bounded extension `CustomMessageEntry`
remains part of the native product session. These overlays also stay out of
semantic-summary requests. Public session formats are unchanged.

Settings expose the current compaction controls:

```json
{
  "compaction": {
    "enabled": true,
    "reserveTokens": 16384,
    "keepRecentTokens": 20000
  }
}
```

`enabled` gates automatic summary generation, not known-limit admission. The
nonnegative integer `reserveTokens` is an estimated output allowance, not a
provider-enforced output cap. Optional positive integer `contextWindow` is a
pipy-only deployment ceiling; the smaller of it and declared model metadata is
used. Defaults/placeholders/fallback copies do not establish model capacity.
`keepRecentTokens` remains reported but inactive.

Both manual and automatic summaries preflight the exact auxiliary request: prior
summary, optional labelled retained task orientation, the removed messages (tool
results truncated as above), final instruction and reserve. A summary that remains oversized after bounded excerpt preparation
publishes nothing. Ordinary hooks still run once and can narrow the final
request enough to fit; summary refusal alone is not a failed agent run. The exact
frozen ordinary request is checked after those hooks and before renderer/provider
admission. A remaining overflow settles as a recoverable preparation refusal,
without another summary attempt, provider call or empty assistant response.
Accepted compaction survives a later ordinary refusal. Persistence failure after
acceptance still escapes unchanged, without rollback or automatic recovery.

A persistent session's first provider iteration has a specific boundary: its new
accepted user anchor is not persisted until canonical turn-start settlement after
preparation. A latest-group cut that keeps only that anchor writes a compaction
entry whose first kept entry is the compaction itself, as Pi's
`appendCompaction(summary, null)` does. Turn-start, refusal or cancellation
settlement then persists the accepted user once, after that entry, so reopened
context is the summary followed by the prompt. Any other cut whose boundary has no
durable origin still refuses. Later provider iterations can summarize to that same
anchor once it has a real origin.

When one tool result alone overflows the window, that turn is refused: the newest
cycle is always kept verbatim (Pi also fails such a turn after one
compact-and-retry attempt). The next prompt recovers: its automatic compaction
summarizes the oversized turn away, with the result truncated in the summary
input, and admits the new request. If the summary input is still too large after
tool-result truncation, pipy uses the bounded excerpt recovery below. An
intrinsically oversized new prompt remains protected verbatim and is still
refused; a later fitting prompt can summarize that older turn away without `/new`.

After refusal, reduce input/tool context or correct the context limit/reserve. In
the interactive session, bare `/compact` can summarize already persisted groups
before the next prompt (it retains two recent groups and also preflights its own
request). If a provider rejects context below the estimate, try manual compaction
or start a new session. SDK callers can correct injected settings for the next
submission; when explicit compaction/context replacement is needed they currently
close and create a new session, since public compaction controls are not exposed.
These heuristics are not exact tokenization or guaranteed fit; live-provider
budget accuracy and summary quality remain unverified. See the
[budget contract](harness-spec.md#model-aware-request-budget-contract) for arithmetic,
policy capture and cancellation precedence.

## Oversized summary recovery (DF1-F5b)

This is an intentional extension beyond Pi. When the normal private compaction
request fails estimated admission, manual and automatic compaction prepare
incomplete textual excerpts instead of repeating that rejected request. There
is still only one provider summary operation, with the captured bounded transient
retry policy; there is no chain of intermediate summaries or overflow retries.
The selected safe cut and its retained messages do not change.

Preparation scans the auxiliary messages once into chronological units. Each
assistant plus its consecutive tool results is indivisible. It selects the first
16 and last 16 units, then tries per-unit allowances of 2048, 1024, 512, 256 and
128 characters. If necessary it keeps 16, 8, 4, 2 or 1 units at 128 characters,
retaining the two edges in chronological order. At most ten candidates are
estimated. Each contains fixed recovery instructions, an explicit incompleteness
warning, source positions/counts, JSON-escaped evidence and a final instruction.
Each candidate uses ordinary conservative full-request estimation and the original
output reserve. If none fits, compaction refuses with context unchanged.

A unit shares its available text allowance across its actual content and argument
fields, after identity/role framing and omission-marker space. Previous recovery
warning prefixes are removed from prior-summary evidence so they do not crowd
out real continuity. Text fields use head/tail excerpts with counted omission
markers; tool arguments
are labelled text, never shortened executable call JSON. Calls and results in
an included unit keep exact names and correlation IDs. A unit with more than 64
messages or calls, or whose excerpt and identity framing exceeds its allowance,
is omitted in full. Middle units, assistant thinking, long prior-summary text,
retained task orientation, custom focus and attempted file-operation metadata
may therefore be partly or wholly absent. Metadata is extracted from original
parent records before tool details are stripped, as with normal summaries; nested
children are not promoted into separate history messages. Branch summaries use
the unchanged shared builder and do not acquire this recovery policy.

Successful recovery text is also bounded: at most `min(2048, input_allowance // 8)`
characters of generated text, plus a counted head/tail omission marker and the
fixed warning. This bounds accepted context, not provider generation. Excerpts
may end mid-statement; unfinished claims are unknown. The warning is prepended
by pipy to the accepted and durable summary, and survives later compactions even
if a provider leaves it out, without stacking leading copies echoed by a provider. It states that some earlier information is absent
and original transcript entries were not rewritten. The terminal displays that
fixed warning after a new recovery redraw; the plain REPL includes it in the
notice. An explicit outcome flag distinguishes new recovery from a normal
compaction whose previous continuity was already incomplete. Headless
completion stays silent as before; its private product summary carries the warning.
Ctrl+O, resume and tree inspection can reveal the durable warning and summary.

Recovery replaces prior continuity once and actually removes the original cut;
it does not repeatedly submit the same oversized summary. The whole auxiliary
request and final ordinary request still need admission. An output reserve,
system/tools, retained prompt/cycle or attachments can leave too little room;
provider acceptance and summary quality are not guaranteed. Reduce the new input
or correct the budget when even recovery framing cannot fit.

Excerpt work and generation stay detached and private. The complete original
witness is checked again after preparation, on managed reissues and before
acceptance. Failed/empty/tool-requesting results, cancellation and stale work
publish no partial compaction. Accepted live state still precedes durable append;
persistence failures escape without rollback or automatic retry. Original tree
entries remain append-only and navigable; no session schema changes are needed.

## Durable session behavior

When compaction changes history, pipy appends a `compaction` tree entry with the
summary and the first retained entry ID; an ID equal to the entry's own ID keeps
no earlier entry and survives fork and clone as the copy's own ID. An optional retained-user entry ID
represents a safe noncontiguous user-plus-tool-cycle suffix. Anchored records are
validated against the effective historical branch, reconstructed chronologically,
and remapped strictly on fork; later cuts cannot restore content already removed.
That boundary may precede the previous compaction entry: a second cut works even
after only one new user group. On
resume, `/tree` navigation, fork, clone, and import, pipy rebuilds the active branch
with that compaction boundary honored. Coding context restores the summary in
the system suffix and keeps real messages separate, so a summary does not become
another user group. An uncompacted destination or `/new` clears the suffix.

Compaction counters describe the current run, independently of a restored branch
summary. Startup can restore a summary with zero compactions in the new run;
navigation replaces the summary while preserving cumulative run counters.

Under known model limits, automatic compaction first keeps the newest user group.
If that candidate remains oversized after prior summary context is included, pipy
can retain the accepted user and newest complete tool cycle while summarizing
older settled cycles together with older groups in one request. The protected
newest cycle may still be too large, in which case final admission refuses the
request. Manual and unknown-limit compaction keep their existing whole-group
behavior. Model and thinking settings restore from the full raw ancestry
independently of retained messages.

Persistence remains state-first: live history, summary, and counters advance
before the synchronous tree append. A write failure propagates before the success
diagnostic and does not roll back or retry. Tree memory can also advance before
the file write fails; this is not an atomic durability guarantee.

This means:

- continuing after compaction sends the reduced active context, not all older
  turns;
- sibling branches remain available in the native session tree;
- exports can still include the full product session data because the JSONL file
  is append-only;
- `pipy-session` catalog records remain metadata-only and do not become the
  product session source.

## Extension gates

Extensions can observe or block session compaction through the
`session_before_compact` hook. If an extension blocks compaction, pipy reports a
safe diagnostic such as `compact blocked by extension` and applies no compaction
cut. The hook may still perform its separately authorized model mutation.

The gate continues to offer `ctx.set_model(...)`. If that call successfully
replaces the model during automatic compaction, it replaces the binding and
clears history while an accepted coding run is active. The stale run then raises
`CodingContextChangedError` and closes the session through existing exceptional
cleanup; it cannot submit an ordinary provider request or republish its old
history. Manual `/compact` runs outside an accepted coding run, so the same gate
mutation remains valid and the next prompt can use the selected model. Per-provider
and tool hooks continue to deny `set_model` by returning `False`.

## Limitations and follow-ons

- Auxiliary summary tokens and cost are not yet included in the session usage
  totals, footer cost meter or run result, so those totals under-report provider
  spend when compaction runs.
- A failed automatic summary leaves the threshold condition unchanged. A later
  provider iteration can therefore attempt another summary and repeat the bounded
  failure notice. Retry policy and auxiliary attempt accounting remain later work.
- Tool-result truncation alone does not bound a whole summary request. Pipy's
  bounded incomplete-excerpt recovery can reduce oversized auxiliary input,
  including stopped text, under normal whole-request admission. If even its
  minimum candidate cannot fit, compaction refuses without accepting a cut.
  This recovery extends Pi; estimated admission is not a provider guarantee.
- Semantic summaries are lossy provider output. Synthetic tests cover the supplied
  facts and request/reopen continuity; the live microevaluation below covers short
  recall tasks, while summary quality on longer coding tasks remains unverified.
- `/compact <custom instructions>` is not accepted yet; use bare `/compact`.
  Only the built-in summary instructions are used.
- Compaction is lossy for future provider requests: older details may no longer
  be in context unless you navigate or resume from a branch point that includes
  them before the compaction boundary.

For the broader session model, see [Sessions](sessions.md) and the maintainer
spec [Session Tree](session-tree.md).

## Context-elision evaluation (2026-10-11)

A live synthetic evaluation compared current automatic compaction with an
experimental request projection that omitted older large successful read outputs.
It used `gpt-6.1-sol`, an artificial 24,000-token estimated ceiling, and four
matched pairs per case (24 sessions total).

| Retention case | Current compaction | Experimental elision |
| --- | --- | --- |
| Facts in preserved user prose | 4/4 | 4/4 |
| Fact in an old read, source still available | 4/4 | 4/4 |
| Fact in an old read, source unavailable | 4/4 | 0/4 |

Elision avoided 12 summary calls but required four rereads. Including one repeat
probe per session and all summary requests, uncached input tokens increased 49%.
Median elapsed time fell 51% and 19% in the two successful cases; timings include
host-load noise. All durable histories were preserved and reopened successfully.

The result supports keeping the current compaction default. Generic elision lost
transient evidence and did not establish cost savings. These short recall tasks
do not establish performance on longer coding tasks; repeat probes are not
independent retention observations. The experiment changed no runtime defaults.
See the [full method, results and follow-up](specs/2026-10-11-context-elision-evaluation.md)
and [counter-only measurement](specs/2026-10-11-context-elision-measurement.json).

## D1 implementation contract

D1a implements structural provenance, repeated durable cuts and destination-summary
rebuilds. D1b implements canonical semantic generation, cancellation and conditional
acceptance. Task selection and status live only in
[the backlog](backlog.md). D1 changes semantic continuity at existing whole-user-
group boundaries, with no budgeting, within-run cuts, retries, custom `/compact`
instructions, or RPC controls.

The coding/product composition owns one auxiliary no-tool summary operation.
Keep `native.agent.history` mechanical. Live D1 selection still removes whole user
groups; D3b2 generalizes the mechanical and state invariant to positive actual
message removal, permitting zero removed groups for the inactive cycle selector.
Use the existing branch-summary request capability as the starting seam, but run
D1's completion through `ProviderTurnExecutor` with canonical cancellation, a
private status-only retry translator and
`ProviderTurnDeltaPolicy(text=False, reasoning=False)`.
Do not copy the direct `provider.complete` call or run tools in a
second agent loop. The shared branch helper captures one provider binding for
request labels and execution, including across header-callback acquisition.
Broader branch-navigation changes are outside this slice.

For the historical D1 whole-group slice, the summary input contained the previous
summary and exact dropped conversation prefix. Current selection supplies the
cut's exact immutable removed tuple, including noncontiguous anchored cuts, plus
the retained user separately as labelled task orientation; `build_summary_request`
then cuts each tool result to 2000 characters (Pi `serializeConversation`). Do not recompute
user-group boundaries in the coding layer. Instructions preserve goals, decisions, constraints, relevant files,
verified results, and unfinished work, distinguishing facts from unresolved
questions. Conversation content is data to summarize. Retained groups remain
verbatim, with complete tool exchanges and correlation identity. Accept only a
successful, nonempty text result without tool calls. Replace the previous summary
with the combined summary rather than stacking summaries. A deterministic test
can prove supplied facts and request continuity; it cannot establish live summary
quality.

`CodingProductSessionContext` carries a separate optional prior summary and
parallel origin entry IDs. The product loader resolves the summary structurally
from the latest active compaction entry, never by recognizing prose, and supplies
real retained messages and their originating entry IDs separately.
The guarded `CodingSessionState.rebuild_history` transition accepts
an explicit summary suffix whose default is empty. The coordinator passes the
loaded destination summary to that transition for **every** tree rebuild:
startup/resume, `/tree`, `/fork`, `/clone`, `/import` and `/new`. An uncompacted or
empty destination clears the suffix; a compacted destination installs only its
own summary. Never carry the source branch's suffix into the destination.

This intentionally replaces unconditional suffix clearing for a compacted
destination while preserving the default clear behavior.
`test_rebuild_loads_exact_context_and_preserves_cumulative_counters` covers both
cases; the session-tree suite pins compacted/uncompacted destination replacement.
The two persistence-failure tests below are additional requirements, not
an exhaustive list of affected tests.

Immediate and rebuilt coding context must have equivalent summary placement and
real retained history, so the synthetic summary user message in the current tree
projection does not count as another user group. Preserve other tree clients'
existing projection and the JSONL schema where possible; do not change custom-
message or branch-summary semantics incidentally. Capture the exact first retained entry from the active
projected history, including entries retained from before the last compaction.
The durable writer consumes that identity instead of counting only users since
the last compaction. If a durable mapping cannot be established, refuse before
acceptance; ephemeral sessions still compact without a disk requirement.

### Guarded snapshot and acceptance

Use existing `coding_effects.lock` (also `mutation_io_lock` and the tree lock)
then the session/generation mutex. Never acquire them in reverse order.

| Snapshot family | Owner / guarded readers | Invalidating writers |
| --- | --- | --- |
| Exact provider binding | `CodingSessionState` binding/provider/model readers and new snapshot reader | Begin, refresh/rebind/unavailable, model/reload publication |
| History and previous summary | State history/suffix readers and snapshot/acceptance APIs | Begin, append, mirror, clear, rebuild, rebind and accepted compaction |
| Active tree and branch | `RunControlState` tree section and all `NativeSessionTree` context/branch readers | Tree replacement, append, navigation and branch/leaf changes |
| Generation and admission | `SessionGenerationRef` plus coding-effect lifecycle owner | Publication/gate changes, retirement and terminal close |
| Pending summary | One caller-owned operation; worker returns a detached result only | Cancellation, refusal, acceptance and disposal |

Capture exact binding, tree and generation identities, branch position, previous
summary, history and lifecycle eligibility coherently. An owner-issued revision
or equivalent identity must detect equal-content replacement and change-away/
change-back history; all affected writers and snapshot readers participate in
that guard. Tree snapshot identity must likewise detect intervening navigation
or mutation rather than relying only on a leaf that could be restored.

Run provider I/O, header/extension callbacks and painting outside both locks.
Do not hold an exclusive effect lease across summary I/O if a callback can need
that lease. Reacquire the established lock order for the final freshness and
liveness check plus state acceptance in one uninterrupted section. Refuse stale,
cancelled or terminal work. After acceptance, release the session mutex before
the synchronous persistence callback, retaining the outer tree mutation ordering
until it completes. Provider workers never publish or append independently.
The freshness identities and their guards are explicit:

- `CodingSessionState.compaction_snapshot()` and `compaction_matches()` read the
  exact binding and history epoch under the session mutex. Append, mirror, clear,
  rebuild and accepted compaction advance the history epoch, including equal
  writes. Fresh binding identity covers begin/refresh/rebind/unavailable and
  assignment-only model/reload publication. D1b0's run witness remains separate.
- `NativeSessionTree.mutation_epoch` uses the tree lock. `_load_entries`,
  `_append_entry`, `branch`, `reset_leaf`, `set_leaf` and `branch_with_summary`
  advance it before fallible work, detecting restored leaves and failed writes.
- `RunControlState.tree_pointer_epoch` uses the outer tree/effect lock; every
  `session_tree` assignment advances it, including changes away and back.
- `SessionGenerationRef.publication_epoch` uses the session mutex and advances
  when `publishing()` opens and closes, including refused or failed publication.
  Exact generation identity/id and terminal admission also participate.

Header-callback acquisition is followed by another freshness check before
provider admission. Deterministic tests cover these readers and writers.

Use the current terminal interruption and external-abort bridges. Summary output
does not stream as ordinary assistant transcript content. Late provider completion
cannot mutate state or disk. Queued input observed during summary work remains
with the existing input owner; no summary-specific queue may consume and lose it.
Preserve the canonical executor's completion/cancellation ordering and already-
admitted callback semantics.

### Automatic-generation cancellation

D1b propagates cancellation out of automatic summary generation before
constructing the ordinary provider request, invoking its request hooks, or
refreshing tool renderers. Returning only a diagnostic would let terminal Escape
fall through into that request. Use the typed cancellation alternative in the
[harness request-preparation contract](harness-spec.md#d1b-request-preparation-cancellation-contract)
and the canonical loop's existing cancellation settlement. Keep the accepted
message anchor and exclude request-only overlays in the returned history.
Steering and local commands stay with the existing input owner; no pending
cancellation side channel or synthetic request is needed. Manual cancellation
ends `/compact` without publication and leaves queued input deliverable.

Reuse the branch-summary request/result capability through a small shared helper,
while preserving branch-navigation behavior. For compaction, include prior summary
as labeled content only in the auxiliary summary request, optional labelled
retained task orientation, the exact removed messages, and a final explicit
summary instruction in `messages`: provider adapters can ignore `user_prompt`
when messages are present. Execute with the captured provider binding and the
existing run-owned canonical executor, not a newly resolved provider or a second
agent loop. Summary requests and results stay private product content.

### Guarded run context and stale automatic summaries

D1b depends on the implemented D1b0 [guarded coding-run publication contract](harness-spec.md#guarded-coding-run-publication-contract).
A retained authorized model control can replace the binding
between the coding run's initial history read and its preparation mirror. This
lost update is prevented by the run witness before semantic summary generation
adds its longer freshness window. Guarding only the final history mirror or only the
summary result would miss earlier canonical message and history writes.

The state-owned run witness distinguishes context replacement from legitimate
canonical appends, mirrors, usage and compaction. Every such mutable publication
validates a present witness under the state mutex. With no active run witness,
existing session-thread-owned shell-context and manual-compaction writes remain
admitted. Run-dependent history/binding reads validate it too, including the
prepared-history read-back after request hooks. The composition append wrapper
holds the outer tree/effect lock across live acceptance and synchronous durable
append, releasing the state mutex before filesystem I/O. Context replacement
still succeeds through its current owner; a stale run's next guarded write raises
a bounded coding-context exception before mutation.

D1b additionally checks its complete summary freshness snapshot. Any freshness
loss during automatic summarization raises the same bounded exception before
ordinary request construction or turn-start publication, even when cancellation
and mutation coincide. Unchanged-context cancellation uses the normal typed
preparation alternative. Manual stale compaction reports refusal without summary
publication. The broader summary snapshot still detects same-context appends,
metadata/tree changes and generation windows that need not replace a run context.

The exception escapes `CodingSession.run`; existing controller exception cleanup
closes the session lifetime. It does not return to the prompt, produce a normal
finalized result, or manufacture the ordinary provider-cancellation event path.
Existing callers retain their current exception handling; D1b0/D1b add no new
CLI/RPC error-to-result conversion or traceback-hiding promise. Error text carries
no summary or provider failure body. Live recovery after context replacement is
not selected.

Tests preserve the newer binding/history/tree/usage at guarded write boundaries,
including the pre-summary preparation mirror, canonical append, summary acceptance
and final mirror; they also pin exceptional lifetime cleanup and no ordinary
provider request after an automatic stale summary. Already admitted synchronous
observer/render callbacks retain their existing semantics; the guard does not
retract callback effects or replay earlier tools.

### Failure and validation

Generation exceptions, failed/empty/tool-requesting results, cancellation,
extension veto and stale snapshots publish no history, suffix, counters or tree
entry. Extension veto invokes no provider. Diagnostics remain bounded and do not
copy provider failures or summary bodies into workflow metadata.

Retain the current **state-first persistence** contract: accepted live history,
suffix and counters advance once, then the durable callback runs. Persistence
failure propagates before success diagnostics/footer and does not roll back live
state or retry the append. The tree also updates memory before its file write,
so disk may differ from both live and tree memory after failure. This is not an
atomic durability promise. Preserve the tests
`test_compaction_callback_failure_propagates_after_state_advances` and
`test_manual_compaction_persistence_failure_precedes_diagnostic_and_footer`.

Decisive D1 acceptance covers prior-summary input; exact retained tool exchanges;
a second cut after only one added group; reopen after both cuts; no synthetic
summary group; failure/veto/cancel and manual stale refusal; automatic-stale
exceptional lifetime cleanup with no ordinary provider request or stale mutable
publication; late completion; each guarded
invalidating writer; unchanged request-only extension overlays; automatic
compaction affecting the same next request; and state-first persistence failure.
Full product summaries stay private in provider context and native JSONL.
Workflow events remain counts/labels only.

Expected owners are coding state/product-context coordination, a bounded summary
service, `repl/provider_selection.py`, `repl/collaborators.py`, and wiring, with
narrow tree provenance and cancellation adapter changes as needed. Do not move
provider construction into the headless coding package. Update these docs,
relevant harness/session-tree/session-storage contracts and release notes with
the behavior. Run focused history/state/product-session/compaction/tree/overlay
and cancellation tests, `just check`, `just docs-build`, `git diff --check`, and
PTY smoke when interactive cancellation changes.
