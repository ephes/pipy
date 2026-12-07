# Durable compaction (DE29)

Durable compaction replaces an old prefix of a conversation's model context
with a summary entry. Raw history stays in storage; the summary is a head
marker whose `head` is the first entry kept verbatim, so the
[derived context](durable-context.md) starts with the summary and continues
with the kept entries. The port follows Pi 1.5.0 `harness/compaction.ts`
(pin `f9a26365`), spec §8.7.
[Work orders](specs/2026-12-07-durable-de29-slices.md)

**Status.** DE29a (the pure core, `compaction.py`) and DE29b (manual
compaction when idle, `compaction_task.py`) have landed. A host defines the
`pi.compaction` task with `define_compaction(...)`, registers it with its
scheduler and calls `compact(session, definition, conversation_id,
instructions)`. Durable product sessions do not register it yet and still
refuse compaction. Placement while busy (DE29c), hooks, retries and the
restart limit (DE29d) and the generation thresholds (DE29e/f) follow; views
and watches of compaction status follow DE28 (DE29g).

## Policy

The host setting `compaction` (see [agent configuration](durable-agent.md))
gives the policy. A `modelOverrides` entry keyed `provider/modelId`
overrides it field by field; a field given as `None` keeps the
harness-wide value.

| Field | Default | Meaning |
| --- | --- | --- |
| `enabled` | `true` | Threshold and overflow compaction. Manual compaction ignores it. |
| `reserveTokens` | 16384 | The blocking threshold is `contextWindow - reserveTokens`; a summary may use `floor(0.8 * reserveTokens)` output tokens, at most the model's `maxTokens` when that is positive. |
| `keepRecentTokens` | 20000 | About how many recent tokens a compaction keeps verbatim. |
| `backgroundTokens` | 32768 | A background compaction starts this far below the blocking threshold; `0` disables it. |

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
note. System messages and thinking are omitted. Argument keys follow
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
   checkpoint: `attempt`, `model` (`provider`, `modelId`), `maxTokens`,
   `tail` (the newest entry of the selected context), `firstKept` and
   `provider`, the prepared provider settings (thinking level, options,
   pricing and the credential material reference) the request is sent
   with. Without a cut it completes with an empty result and removes its
   status.
2. `summarize` re-derives the context at `tail` (immutable), creates the
   conversation's provider session ID in `pi.provider` when there is none,
   and sends the request once: the system prompt and the serialized
   transcript as a single-turn user prompt, no tools, no history messages,
   `cacheRetention` `none`, the provider session ID. The commit that
   classifies the answer records its usage in `pi.usage` and either
   places the summary or fails the task.

A summary is the trimmed text of a completed answer without tool calls. It
is admitted as the write submission `compaction:<taskId>`, through an
internal path (the host inbox keeps refusing `pi.*` kinds): idle with an
empty inbox it is placed at once, or settles `unanswered`/`stale` when its
head is older than the newest placed head. The task completes with
`{submissionId}`, removes its status and the recorded `compactionFailure`.
While a generation runs or the inbox holds items the write is queued; until
DE29c a boundary settles a queued summary `unanswered`/`not_supported`.

| Outcome | Result | `pipy.live` |
| --- | --- | --- |
| Summary placed or settled stale | `completed`, `{submissionId}` | status and `compactionFailure` removed |
| Nothing to compact | `completed`, `{}` | status removed |
| No model (`spec` is `None`, or the pinned model is not the definition's) | `failed`, `no_model` | `compactionFailure` |
| Error, tool call, empty text, or a summary longer than a native message | `failed`, `model_error` | `compactionFailure` |
| Aborted | `aborted` | status removed, no failure |

The spend is recorded in the classifying commit, also for a failed or stale
summary. A crash or close before that commit leaves no usage: the reopened
owner sends the pinned request once more per cut. After it nothing is sent
again. Retries with a durable backoff, `beforeCompact` and the restart
limit follow in DE29d; until then a compaction cut off `restartLimit` times
faults like any other task kind.

Native providers take no per-request output limit, so the pinned
`maxTokens` (`min(floor(0.8 * reserveTokens), model maxTokens)`) is not
sent; the ordinary loop's summaries have the same limit.
