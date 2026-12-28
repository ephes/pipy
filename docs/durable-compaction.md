# Durable compaction (DE29)

Durable compaction replaces an old prefix of a conversation's model context
with a summary entry. Raw history stays in storage; the summary is a head
marker whose `head` is the first entry kept verbatim, so the
[derived context](durable-context.md) starts with the summary and continues
with the kept entries. The port follows Pi 1.5.0 `harness/compaction.ts`
(pin `f9a26365`), spec §8.7.
[Work orders](specs/2026-12-07-durable-de29-slices.md)

**Status.** DE29a (the pure core, `compaction.py`), DE29b (manual
compaction when idle, `compaction_task.py`), DE29c (placement while the
conversation is busy, `compaction_placement.py` over the write admission
it shares with a reset, `write_admission.py`), DE29d (hooks, retries,
the restart limit and recovery, `compaction_recovery.py`), DE29e (the
background threshold, `generation_compaction.py`), DE29f1 (the blocking
threshold, same module), DE29f2 (overflow compaction,
`generation_overflow.py`), the observation half of DE29g (the status in
conversation views and watches) and DE29h (the product session, RPC and
TUI, `product_compaction.py`) have landed, and DE29i compares the
product against a pinned Pi capture
([Pinned comparison](#pinned-comparison-de29i)). A host defines
the `pi.compaction` task with `define_compaction(...)`, registers it with
its scheduler and calls `compact(session, definition, conversation_id,
instructions)`; a registered definition also enables the background
and blocking thresholds and the overflow compaction of every generation
that scheduler runs. Durable product sessions register their own (see
[Product sessions](#product-sessions-de29h)).

## Policy

The host setting `compaction` (see [agent configuration](durable-agent.md))
gives the policy. A `modelOverrides` entry keyed `provider/modelId`
overrides it field by field; a field given as `None` keeps the
harness-wide value.

A conversation can have its own settings: the `compaction` field of its
`pi.agent` (`AgentChange(compaction={...})`, Pi 1.12), which owned children
and forks inherit. Each field comes from the first of these that sets it:
the conversation's `modelOverrides` entry, the host's, the conversation's
own fields, the host's general value. One exception: the conversation's
`enabled: false` also beats the host's `modelOverrides` entry. Thresholds,
overflow compaction, range selection and the product's
`configuration().auto_compaction` all use it.

| Field | Default | Meaning |
| --- | --- | --- |
| `enabled` | `true` | Threshold and overflow compaction. Manual compaction ignores it. |
| `reserveTokens` | 16384 | The blocking threshold is `contextWindow - reserveTokens`. It does not limit a summary's output. |
| `keepRecentTokens` | 20000 | About how many recent tokens a compaction keeps verbatim. |
| `backgroundTokens` | 32768 | A background compaction starts this far below the blocking threshold; `0` disables it. |
| `contextWindow` | none | Native: a ceiling on the model's context window in both thresholds. |

The names and defaults equal the ordinary loop's `settings.json`
`compaction` keys. The ordinary loop keeps its own mechanical compaction;
nothing in DE29 changes it.

## Token estimate

Selection and thresholds use the pi-ai 1.5 estimate: characters divided by
3.5, rounded up per message. Characters are UTF-16 code units, as
JavaScript counts them, so a character outside the Basic Multilingual Plane
counts two.

| Message | Counted characters |
| --- | --- |
| User | Its text. |
| Assistant | Text and thinking blocks, and per tool call its name plus the compact JSON of its arguments. |
| Tool result | Its text blocks (without joining newlines) and 4800 per image. |
| System | Its text and non-empty sections joined by blank lines, plus the JSON of added tools (`name`, `description`, `parameters`) and of removed tool names, each rounded separately. |

The ordinary loop's estimate (4 characters per token) is unchanged.

The context estimate takes the usage of the newest assistant answer
appended after the head marker whose usage is positive, and adds the
estimates of every model message after it and of the planned messages.
Usage measured before the head marker never counts: that request did not
include the summary.

## Range selection

Selection is a pure function of the committed context view and
`keepRecentTokens`:

1. Cut candidates are entries after the head marker whose contribution
   starts with a user or assistant message. Tool results, system entries,
   display-only entries, omitted entries and excluded (`error`/`aborted`)
   answers are never candidates. A user entry is not a candidate while a
   result of the preceding assistant's calls still follows it.
2. Walking back from the tail, the estimates of each contribution are
   added. At the first entry where the sum reaches `keepRecentTokens`, the
   cut is the first candidate at or after it, or the newest candidate.
3. Nothing is compacted when the sum never reaches the budget or when only
   the head marker would be summarized.

The summarized messages are the head marker's (an earlier summary is
summarized again) and those of the entries before the cut, with each
assistant's tool results after it in call order.

## Summarization request

The summarizer receives two messages: a fixed system prompt and a user
message with the serialized transcript in `<conversation>` tags, the
structured checkpoint prompt (`## Goal`, `## Progress`, …) and, when the
compaction has instructions, `Additional focus: <instructions>`. The
transcript writes `[User]: …`, `[Assistant]: …` and
`[Assistant tool calls]: name(key=<JSON>, …)` lines and `[Tool result]: …`
truncated to 2000 UTF-16 units with a `[... N more characters truncated]`
note. System messages and thinking are omitted. When the cut
ends the summary a migrated session, or a copy of one, carries in its system
prompt, the transcript starts with that summary, as with one a head marker
holds. Argument keys follow
JavaScript property order (integer-like keys first, ascending). Arguments
that are not a JSON object, or nest too deeply for Python to walk, print
their stored text and count its length. Where the cut would split a surrogate
pair, it moves before the pair.

## Summary entry

```text
{kind: "pi.compaction", head: <first kept entry>,
 model: [user "The conversation history before this point was compacted into
        the following summary:\n\n<summary>\n…\n</summary>"],
 data: {reason: "manual" | "threshold" | "overflow"}}
```

A summary longer than a native user message (256 KiB) cannot be drafted.

## Manual compaction (DE29b)

`compact(session, definition, conversation_id, instructions=None)` admits a
manual compaction in one commit: a conversation-owned `pi.compaction` task
(version 1, not background) and its status in `pipy.live`:

```text
compactions: [{taskId, trigger: "manual", blocking: false, attempt: 1}]
```

Statuses stay in task ID order; the list is removed once empty. The
compaction does not make the conversation busy.

`define_compaction(spec, *, auth_path, env, ...)` takes the same
construction inputs as `define_generation` and a `settings` source (a value
or a getter) whose `compaction` policy is read at selection. The task
summarizes with `spec`, the model a native generation is bound to; native
has no per-conversation model getter yet.

The task runs two phases:

1. `select` derives the committed context, selects the cut with the
   model's `keepRecentTokens` and pins the summarization request in its
   checkpoint: `attempt`, `model` (`provider`, `modelId`),
   `tail` (the newest entry of the selected context), `firstKept` and
   `provider`, the prepared provider settings (thinking level, options,
   pricing, the credential material reference and the host's applied
   `stream` options, DE45c-R5) the request is sent with. Without a cut it completes with an empty result and removes its
   status.
2. `summarize` re-derives the context at `tail` (immutable), creates the
   conversation's provider session ID in `pi.provider` when there is none,
   and sends the request: the system prompt and the serialized transcript
   as a single-turn user prompt, no tools, no history messages,
   `cacheRetention` `none`, the provider session ID. For a family pi-ai
   retries inside the request, a failure before the response opened is sent
   again up to the frozen `stream.maxRetries` times, so one attempt makes
   at most `1 + maxRetries` provider calls
   ([inner retries](durable-sleep-retry.md)); the retries are not stored.
   The commit that
   classifies the answer records its usage in `pi.usage` and either
   places the summary or fails the task.

A summary is the trimmed text of a completed answer without tool calls. It
is admitted as the write submission `compaction:<taskId>`, through an
internal path (the host inbox keeps refusing `pi.*` kinds); see
[placement](#placement-while-busy-de29c). The task completes with
`{submissionId}` and removes its status. A recorded `compactionFailure` goes
with it, unless it counts failed automatic attempts and the summary has not
landed: a queued summary removes it when the boundary places it, a withdrawn or
stale one keeps it ([failure limit](#failure-limit)).

| Outcome | Result | `pipy.live` |
| --- | --- | --- |
| Summary placed | `completed`, `{submissionId}` | status and `compactionFailure` removed |
| Summary queued or settled stale | `completed`, `{submissionId}` | status removed; `compactionFailure` too, unless it counts failed automatic attempts |
| Nothing to compact | `completed`, `{}` | status removed |
| A `beforeCompact` hook declines | `completed`, `{}` | status removed |
| No model (`spec` is `None`, or the pinned model is not the definition's) | `failed`, `no_model` | `compactionFailure` |
| Error after any retries, tool call, empty text, an answer that stopped at the output limit, or a summary longer than a native message | `failed`, `model_error` | `compactionFailure` |
| Cut off `restartLimit` times in a row | `failed`, `restart_limit` | `compactionFailure` |
| Faulted, or orphaned on abort | `faulted` / `orphaned` | `compactionFailure` with the fault message or orphan reason |
| Aborted | `aborted` | status removed, no failure |

The spend is recorded in the classifying commit, also for a failed or stale
summary. A crash or close before that commit leaves no usage: the reopened
owner sends the pinned request once more per cut. After it nothing is sent
again, so each attempt is paid once per cut at most.

A summary request names no output limit of its own (Pi 1.12): it gets what a
turn of the model gets. An answer that stopped at that limit is not a summary,
because its end is missing; the compaction fails with "Summarization hit the
token limit; the summary is incomplete" and the context stays as it was. The
ordinary loop's compaction and branch summaries fail the same way, with their
general failure message.
Checkpoints stored by earlier versions carry a `maxTokens` that nothing used;
they still run.

## Placement while busy (DE29c)

The commit that classifies the answer admits the summary as Pi
`admitSubmission` admits a write:

| Conversation | The summary write |
| --- | --- |
| Busy: a generation is live, or the product's latest run is still active (also while it waits for after-run tasks) | Queued in `pi.inbox`; the next `postTools` or `final` boundary places it. |
| Idle, inbox with items, product conversation | Queued behind them; a `final` boundary runs in the same commit: writes first in ID order, then the users it selects (`queue_modes` of `define_compaction`, default one at a time each), which start one run. |
| Idle, inbox with items, no product binding | Queued; nothing could start the run a boundary selects users for. |
| Idle, empty inbox | Placed at once. |

A boundary places queued writes, summaries included, in ID order. Each
whose head is older than the start of the active range, including a range
an earlier write of the same boundary started, settles
`unanswered`/`stale`. So when two summaries land together, the one that
cuts before the other's head is stale and an equal or later cut lands, and
the context starts at the furthest head. A reset queued before a summary
makes it stale; one queued after it lands last. A summary placed at
`postTools` is the start of the context the run's next request is derived
from. A `pi.compaction` write whose shape is not exactly a summary draft,
or whose head is not an entry of its conversation, settles
`unanswered`/`not_supported`.

Conversation abort (`aabort_conversation`) aborts a summarizing
compaction, which is foreground work: its status is removed and no failure
recorded. It withdraws queued inputs and keeps queued writes, so a summary
already queued survives it and lands at the next boundary; withdrawing the
submission settles it `unanswered`/`aborted`. `await_idle` waits for a
compaction like any foreground task.

The native scheduler runs one phase at a time (DE05b): a compaction admitted
while a request is in flight summarizes when that phase returns. It then
runs before the tool calls or after-run tasks the phase created, while the
run is still busy; a run that answers without them ends first, and the
summary is placed idle.

The completed projection treats a placed summary as context, like
`pi.system`: it projects no message (conversation views show it from
DE29g). The product binding accepts a run whose first input a compaction's
idle boundary placed.

## Hooks, retries and recovery (DE29d)

**`beforeCompact`.** A scheduler with an agent source asks the selected
extensions' `beforeCompact` hooks after `select` found a cut and before it
pins the request:

```python
def before_compact(compaction, api, context):
    # compaction: read-only {reason, entries, messages, firstKept,
    #             instructions?} — the entries before the cut and their
    #             summarized messages
    return None | {"decline": True} | {"summary": "..."}
```

The first decision wins and later hooks are not asked. A decline completes
the compaction with `{}`; a summary is placed like the summarizer's, without
a request or usage. A hook that raises, returns anything else, or returns a
summary longer than a native user message is reported with its extension
and the next hook is asked. Hooks are not memoized: a crash before the
commit that consumes the decision runs them again (see
[durable hooks](durable-hooks.md)). Work a hook creates under the compaction
holds it `completing` after the summary is placed.

**Retries.** An error answer that is retryable (the generation's
classification: overloaded, rate limits, 5xx, transport errors; never
overflow or quota) is retried while the host setting `retry` allows:
`enabled` and `attempt <= maxRetries`. The commit that classifies the answer
records its usage and sleeps durably until `now + min(baseDelayMs *
2^(attempt-1), maxAgentDelayMs)`; the status shows the backoff:

```text
compactions: [{taskId, trigger, blocking, attempt: 1,
               retry: {from: <scheduled>, at: <until>, error: "<provider error>"}}]
```

After the sleep (also across reopen) the `retry` phase advances `attempt`,
removes `retry` and resends the same pinned request: model, provider
settings and range do not change when the agent or settings do.

**Restart limit.** A compaction cut off `restartLimit` times in a row (a
crash while it runs) fails `restart_limit` with `Compaction was interrupted
once` (or `N times in a row`) instead of sending its request again.

**Scheduler outcomes.** A compaction the scheduler faults (a phase that
throws) or orphans (aborted while no fitting definition is registered,
such as one stored by a newer version, which otherwise stays pending
across reopen) has its status removed and its failure recorded in the same
commit. An abort handler cut off at the limit removes the status only: an
aborted compaction is no failure.

## Background threshold (DE29e)

Before its request, a generation estimates the context it is about to send
(the estimate above, over the committed context at its cutoff, which already
holds the `pi.system` entries its agent appended). When the estimate exceeds

```text
contextWindow - reserveTokens - backgroundTokens
```

of the generation's model, with the policy for that model (its
`modelOverrides` entry applies), and range selection finds a cut, the commit
that ends preparation creates a `pi.compaction` task with reason `threshold`:
conversation-owned, `background`, with the status
`{taskId, trigger: "threshold", blocking: false, attempt: 1}`. It is created
only while `pipy.live` lists no compaction in that commit, so a manual one
admitted during preparation counts. Nothing starts when the policy is
disabled, `backgroundTokens` is `0`, the model's `contextWindow` is not
positive or there is nothing to compact.

The run does not wait for the compaction. Its summary is placed like any
other (queued while busy, idle otherwise), and a failure is recorded in
`compactionFailure` with `trigger: "threshold"`. As background work it is
outside the conversation's ordinary scope: idle waits and a conversation
abort ignore it; `aabort_conversation(..., background=True)` and
`aabort_task` abort it, removing its status. On the sequential scheduler
the generation's request is sent first and the compaction summarizes after
it; a held summarizer request still occupies the phase host.

The threshold needs a registered `pi.compaction` definition: the generation
looks it up on its scheduler and reads the policy from that definition's
`settings` source, the one its selection reads. It starts a compaction only
when that definition summarizes with the generation's model, so threshold
and selection use the same policy; a definition without a model, or for
another model, starts nothing (it would fail `no_model` or select under
another model's `modelOverrides` on every turn). Without a registered
definition nothing is estimated and generation behaves as before. Above
`contextWindow - reserveTokens` the blocking threshold applies instead
(below), and no background compaction starts.

A crash before the preparation commit prepares again and creates the
compaction then; one after it finds the compaction and does not create
another. Each paid request (the generation's and the summarizer's) is sent
once per cut before its classifying commit, as above.

## Blocking threshold (DE29f1)

Above

```text
contextWindow - reserveTokens
```

of the generation's model, with a cut, preparation compacts before it
requests. The estimate covers the context the request would send plus the
`pi.system` entries the agent would append (Pi estimates the view plus the
planned entries); the policy is read once when `prepare` starts, as Pi
reads its settings there. In one commit, instead of appending anything,
preparation creates a `pi.compaction` with reason `threshold` that the
generation owns (not `background`), lists
`{taskId, trigger: "threshold", blocking: true, attempt: 1}` and moves the
generation to `waiting` on it, its `prepare` checkpoint carrying
`compacted` (the task ID) and `threshold: true`. Without an agent the check
runs in the commit that reads the context; with one, in the commit that
would append its system entries, so those entries follow the summary.

The compaction runs as any other, but appends its summary directly (Pi
`placeSummary` for an owned compaction): no write submission, the outcome
`{"entryId": …}`. Once it is terminal, the generation runs `prepare` again:

| The compaction | The generation |
| --- | --- |
| completed with a summary | prepares on the compacted context and sends the request once, even when the kept part is still above the threshold |
| completed without one (a `beforeCompact` decline, nothing to compact under a policy changed meanwhile) | sends the request once on the unchanged context |
| failed, faulted or orphaned | sends the request once on the unchanged context, which often still fits because the reserve is free; `compactionFailure` (`trigger: "threshold"`) stays (Pi fails the run `model_error` here) |
| aborted (`aabort_task` on the compaction) | fails `model_error` with `Compaction was aborted`; no `compactionFailure` |

A generation that compacted starts no other threshold compaction, blocking
or background. A background compaction selected before the blocking one
cuts no further than its summary; its write, admitted later, settles
`stale` (the furthest cut wins, DE29c).

The native generation waits only on graphs the scheduler admits; the
blocking wait is admitted and woken next to the after-run drain in
`generation_run_end.py` (one new `pi.compaction` the generation owns,
created in the waiting commit). A conversation abort (the product's
`abort()`, DE43c4) marks the compaction and the waiting generation in one
commit; both end `aborted` without a provider request, as Pi aborts the
compaction with its generation. The durable TUI's Escape is not wired to
it yet.

A crash before the waiting commit prepares again and creates the
compaction then; after it, the generation keeps waiting across reopen and
the compaction recovers as usual: a cut while it summarizes, or before the
commit that appends the summary, resends the pinned request once; after
that commit nothing. The generation's request is sent once in total, after
the summary.

## Failure limit

Each automatic attempt is a paid request, and one that failed usually fails
again. After three automatic compactions (blocking, background or overflow)
failed in a row, no other starts in that conversation. The count is durable:
`compactionFailure` carries it as `failures` where Pi's three fields do not
tell it (a first automatic failure is `1`, a manual one adds nothing). A summary
that lands in the conversation, also a manual one, removes the record and starts
the count again; one that is only queued does not yet, and an aborted compaction
does not count. A product session reports each failure, whichever commit ends
the compaction, and each overflow while compaction is paused to its `on_report`
as a `task_error` with a fixed text. The terminal and RPC show it as a notice;
print and JSON mode write it to stderr.

## Overflow compaction (DE29f2)

A provider answer that fails with a context overflow is never retried
(DE17). Native classifies it as pi-ai `isContextOverflow` does from the
error message (`is_context_overflow_error_text` over the text the retry
classification reads: the error message plus the API error type and code
the provider lifted from the error body, such as OpenAI's
`context_length_exceeded`) or from the adapter's label
`provider_error_class: context_overflow`, which the HTTP adapter derives
from the status and raw error body with the same patterns without keeping
the body's prose (DE45c-R2; this covers LiteLLM's
`ContextWindowExceededError`). The label decides when the adapter gives
one, so a 413 whose body Pi reads as a rate limit is retried, not
compacted; only without a label does a structured HTTP status 413 count
as overflow (Pi's `413` pattern; Codex and Bedrock build their own
errors). Silent overflow (a successful answer whose
input exceeds the window) and a `length` stop are ordinary answers, as in
Pi, whose generation passes no context window to the check.

When the overflowing request was not itself preceded by a compaction of
this generation, the policy of the request's model (read now, Pi reads its
settings when it classifies) is enabled and range selection finds a cut in
the request's context, the commit that classifies the answer:

- appends the error answer as an attempt entry with its usage (as a retried
  error's: settlement key `<request>:attempt-entry:<id>`, marked
  `intermediate`), and clears the partial;
- creates a `pi.compaction` with reason `overflow` the generation owns,
  lists `{taskId, trigger: "overflow", blocking: true, attempt: 1}`;
- moves the generation to `waiting` on it, its checkpoint back in
  `prepare` with `compacted`, `overflow` (the run's overflow text: the
  answer's error message, else `Context overflow`) and `attempt` (the
  attempt that overflowed).

The compaction appends its summary directly, as the blocking threshold's.
Once it is terminal, `prepare` runs again:

| The compaction | The generation |
| --- | --- |
| completed with a summary | prepares on the compacted context (without a threshold compaction) and sends the same attempt; the error entry is not replayed, so the retry starts with the summary |
| completed without one (a `beforeCompact` decline) | fails `model_error` with the overflow text before any request |
| failed, faulted, orphaned or aborted (also a summarizer that itself overflows) | fails `model_error` with the overflow text; `compactionFailure` records the compaction's own error as usual |

The request frame prepared after a compaction carries `compacted` (also
after a blocking threshold one), so a second overflow takes the ordinary
path and fails the run with its error text; so do an overflow with
compaction disabled (also through the model's `modelOverrides` entry) or
without a cut, and an overflow on a scheduler whose `pi.compaction`
definition summarizes with another model. The retry budget is kept: the
retried request is the same attempt, so the retryable errors after it
still have every retry left that the overflowed attempt had.

A crash before the classifying commit leaves the answer unclassified: the
reopened generation charges the cut-off attempt and requests again, as for
any answer cut before its commit. After it the generation keeps waiting
across reopen; the compaction's pinned request is resent once after a cut
while it summarizes or before its appending commit, never after it; the
generation's retry is sent once, after the summary.

## Observation (DE29g)

A conversation view and watch ([DE28](durable-watches.md)) mount
`pipy.live` where Pi mounts `pi.live`, so `view.docs["pipy.live"]` carries
the compaction status and `compactionFailure`; a document watch of
`pipy.live` (`session.watch_doc(LIVE, conversation_id=cid)`) follows the
same value.

- A compaction is listed from the commit that creates it (the manual
  admission, the generation's preparation commit for a background one, its
  waiting commit for a blocking one) to the commit that ends it. A late
  joiner starts with a summarizing compaction and with its retry backoff
  (`retry: {from, at, error}`), also on a reopened store.
- The value that drops a placed compaction's status appends its
  `pi.compaction` summary entry in the same call; a watched window takes it
  in place, after the entries already shown, with its `head` on a kept
  entry. A blocking summary precedes the generation's answer.
- The value that drops a failed compaction's status records its
  `compactionFailure`; the value that lands a later summary removes it. An
  aborted compaction leaves no failure.
- Native appends an agent's `pi.system` entries in their own commit before
  the preparation commit, so the value that lists a background compaction
  appends no entry (Pi's appends those system entries).
- A crash shows no value that did not commit: after a SIGKILL while the
  summarizer answers or before the classifying commit, the reopened view
  starts with the compaction listed, and the owner resends the pinned
  request once; after that commit it starts with the summary and nothing is
  sent again.

## Product sessions (DE29h)

A durable product session registers a `pi.compaction` definition built
from its profile's generation inputs (same model, credentials, transport),
with its queue modes, next to the generation and the tool; its inspection
knows it too.

- **Policy.** The `settings` option of `create_durable_product_session` /
  `open_durable_product_session` (and the sync factories) takes a
  `HarnessSettings` value or getter; the product reads its `compaction`
  (and, for the summarizer's retries, `retry`). Without it the policy is
  Pi's values with `enabled: false`: manual `compact()` works (it ignores
  `enabled`), no threshold or overflow compaction starts, and explicit
  SDK and `pipy durable` runs are unchanged. The ordinary routes (print,
  JSON, RPC, terminal, the ordinary SDK and every session change) pass the
  `compaction.*` and `retry.*` settings, read at each use
  (`ordinary_startup.harness_settings`), with `enabled: true` by default,
  `backgroundTokens: 0` (only a request that needs the room waits for a
  summary, so none is paid early) and the optional `contextWindow` ceiling.
- **`compact(instructions=None)`** admits a manual compaction in one
  commit and returns a `DurableCompaction` once the task is terminal:
  `status`, the `submission_id` of its summary write (placed, or queued for
  the run's next boundary) or neither ID when there was nothing to compact
  or a hook declined, and for a failure `reason` (`no_model`,
  `model_error`, `restart_limit`) and `error`. Idle, it drives the
  scheduler itself; a summary that drains items a failed run kept starts
  their run, which the call executes; it executes no run a host or SDK
  admission started independently. The drive waits for
  the compactions live when it starts; it follows the runs any summary its
  scheduler executes starts (also another compaction's, one admitted while
  it drives included) and the runs their endings start, and, after its
  pause, a run such a summary started late. A compaction admitted while it drives that has not finished by then
  stays pending and finishes through its own call. While a `resume()` executes, the
  running scheduler takes it and the summary queues for that run's
  boundary; the call drives what is left once the run returns, unless the
  latest run is still active then (a refused or failed `resume()`, or a
  run admitted since): the drive would execute it, so the call waits for
  the next explicit `resume()`, whose scheduler finishes it (DE43c3).
  Refusals
  before any write: `no_input` (no run yet), `busy` (a run is active but no
  `resume()` executes it), `foreign_live_task`, `incompatible` (a changed
  tool catalog), `profile_required`, `invalid_request` (instructions not a
  string).
- **Reopen.** A reopened product admits a live conversation-owned
  compaction and the blocking or overflow compaction its generation waits
  for (any other live compaction stays `foreign_live_task`). `resume()`
  opens the scheduler for them even when the selected run is terminal and
  returns once they are terminal, also across a retry backoff; a `resume()`
  without a profile ignores them and returns a terminal run's committed
  result. A live conversation compaction does not refuse a new input.
- **SIGKILL.** As DE29b: a product `compact()` cut while the summarizer
  answers or before the classifying commit resends the pinned request
  once when the reopened product resumes; after that commit nothing is
  sent; the summary and its spend land once.
- **Surfaces.** The sync SDK's `compact` blocks for the same value. RPC
  `compact` answers with Pi's `CompactionResult` once terminal and
  `get_state.isCompacting` reads the committed `pipy.live` status
  ([RPC](durable-rpc.md)). The durable TUI takes `/compact
  [instructions]` ([TUI](durable-tui.md)).

## Pinned comparison (DE29i)

`scripts/durable_reference/cases/harness-compaction.mts` captures Pi
1.5.0's Harness in eight scenarios of `harness-compaction.test.ts`, driven
through `Conversation.compact()`: manual compaction with instructions and
the next request, nothing to compact, a retried and a failed summarization
(with `compactionFailure` and its removal), a second compaction over the
first summary, an overflow compaction that retries the same attempt, and a
blocking and a background threshold compaction. Pi gives one trace on
MemoryStorage, Node SQLite and Node SQLite reopened before every step
(`tests/fixtures/durable/harness-compaction.expected.json`).
`tests/durable/test_compaction_comparison.py` runs the same steps through
the product session's `submit()`/`resume()` and `compact()` on Memory and
SQLite, with and without a product reopen before every step, and compares
entries, heads, the summarization prompts, the generation requests, the
outcomes, the live status and the usage ledger. Both wires report the
same usage per answer, so the ledger compares counted answers.

Declared differences: Pi's `pi.system` baseline entries (the product runs
without an agent), the error text after `Summarization failed: ` (native
gives the adapter's sanitized HTTP status text). The stored `pi.usage`
spelling is Pi's since P19u
([work order](specs/2026-12-08-durable-p19u.md)), so the ledger is read as
stored on both sides. Pi's background summary
runs beside the request and native's after it; the capture holds Pi's
summary until the answer, the order native always has. Busy placement,
stale placement, hooks, aborts, the restart limit and SIGKILL cuts stay
with the per-case ports of DE29c–h; Esc stays open (DE16l/DE43c).
Reproduction: [DE29i notes](specs/2026-12-07-durable-de29-slices.md#de29i-notes).
