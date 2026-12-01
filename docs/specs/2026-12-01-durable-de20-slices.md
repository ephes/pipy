# DE20 — entry and context derivation

Target: Pi durable `v1.5.0` (`f9a26365568127461c47a07a37dcb42c140a3ac5`),
`packages/durable/src/harness/{context,prompt}.ts` and the tests
`harness-context`, `harness-prompt` and `harness-hook-reads`. Plan row
[DE20 / DE19](2026-10-19-durable-execution-plan.md#milestone-b-complete-scheduling-queues-policies-and-observation),
parity row P14, bridge U48. P14 stays OPEN until DE30 and the pinned
comparison close it.

Paths below are relative to `src/pipy_harness/native/durable/`.

| Slice | Scope | Status |
| --- | --- | --- |
| DE20a | `context.py`: bounds at a cutoff, active entries under the newest head marker, newest edit per target, excluded stop reasons, tool results in call order with missing-result synthesis, the leading baseline. Pure derivation plus a Storage read. | Implemented |
| DE20b | `prompt.py`: named system sections and tool deltas: replay, section rendering, minimal patches, order rewrites and the post-head baseline (Pi `prompt.ts`). | Implemented |
| DE20c | `generation.py`: generation prepares its request from the derived context at its cutoff. System messages become request anchors and their replay the prompt. Malformed correlations fail before the provider. | Implemented |
| DE20d | `entry_reads.py` and `TaskRuntime.entries`: raw-history entry reads for tasks, stable across compaction (U48). Hook reads wait for DE22. | Implemented |

## DE20a acceptance

`tests/durable/test_context_derivation.py` ports the `harness-context` cases to
native messages. Each Session case runs over Memory, SQLite and SQLite with a
reopen leg. Reads go through the Session line. The reopen leg reads every
successful root-conversation view again, at its tail, from the reopened store.
The cases cover the whole transcript without a head, excluded stop reasons with
raw entries kept, self heads and summaries, the newest edit per target,
positional system messages and call-order results, and every baseline case
(late baseline, after a compaction, omitted, replaced, retained and after
another system message). They also cover an interleaved user/tool transcript
across edits and a reset.
Fork views (missing results after a fork, cutoff reads equal to a fork at
each entry) and the invisible-cutoff refusal run on the live store before the
reopen. The range and message refusals run on the pure derivation. With the
bounds captured, a range scan held on the line keeps a concurrent commit
waiting until the scan finishes. The native
derivation over the pinned `context-heads-v1` history reproduces Pi's
recorded views.

## DE20b acceptance

`tests/durable/test_context_prompt.py` ports the `harness-prompt` cases. Each
plan is appended through a Session and read back through the derived
context, whose replay must equal the desired sections and tools in order,
over Memory, SQLite and reopen: in-place replay, minimal patches and
removals, order-only rewrites and re-additions, the rebaseline after a head
that omits deltas on both sides of it, the complete baseline when replay
already matches, tool additions, removals, replacements and order rewrites,
tool changes on the last section entry, and section rendering with tags,
omissions, failures and cancellation. The reopen leg rereads every planned
view of every conversation. A further case pins Pi's boundary: the
post-head baseline omits only `pi.system` entries, so another kind's
section or tool can reappear.

## DE20c acceptance

`tests/durable/test_context_generation.py` runs real generations over Memory
and SQLite. One case checks that the saved request and the wire body follow
the newest head, an edit and an excluded aborted answer, with the cutoff at
the newest entry. Another shows that a call cut off before its result gets
a synthesized error result that is sent to the provider. A third turns
`pi.system` entries into anchors at their positions and replays them into
the prompt. It reuses the ordinary cross-provider projection
(`resolve_request_transcript`), which keeps the later message in place or
collapses, and the collapsed wire prompt. In the refusal cases, duplicate
call IDs, a mismatched tool name, an undecodable model message or a head
after its marker fault the task with no provider call and no answer.
Without the change, ten of the first fourteen cases fail. Review follow-up
cases add more checks. The round index keeps a completed call's real result
when another assistant entry lands before it. Transcript tools must equal
the authorized tools, else the task faults with no provider call. A later
round without system messages falls back to the original seed prompt. Round 2
adds more cases. An omitted indexed round's result goes to no earlier call
that reuses its ID. A result replaced by a system message keeps that message
in place. Hidden tools pass, while a removed unauthorized declaration fails.
Seed anchors must fit the history. As before DE20, they are not checked
against the authorized tools. Round 3 adds two cases: an indexed call falls
back per call to a corrected window result, and undeclared names are skipped
like hidden ones. The existing
generation, DE17 and product suites still pass.

## DE20d acceptance

`tests/durable/test_context_entry_reads.py` ports "pages a task's
conversation history by entry ID range" over Memory and SQLite, plus a read
from a reopened SQLite store. One page is ascending with limit 1, the next
continues from its cursor, and a third is bounded by `minEntryId`/`maxEntryId`.
The whole history comes back descending. After a compaction summary and a
reset, every earlier entry stays in the raw pages next to the new markers,
while the derived context shrinks to the reset. A foreign `conversationId`,
a non-dict query or a foreign cursor raises `TypeError`. A page size below
1 raises `ValueError` before Storage, and the Session keeps reading.

Pi's incremental range cache (`readContextFrom`, `advanceRange`, retention of
kept ranges) has no native counterpart. It changes cost, not the view.

## Left out

- `HookApi.entry()` and `entries()` (U48 hook side) need durable hooks
  (DE22). Pi's "reads raw history and single entries from a hook" case
  stays open there.
- Generation does not yet render agent sections or write `pi.system`
  entries; that belongs with agent configuration (DE21).
- No DE19b/c inbox behaviour is used by these slices. Carried onto DE19b,
  DE20c's derived context replaces DE19b's interim head-range selection in
  generation: it follows the heads DE19b boundaries write and drops a tool
  result whose call lies before the active range (Pi `orderToolResults`),
  also when the round index still names the cut assistant
  (`tests/durable/test_inbox_boundaries.py`). Inbox admission still refuses
  writes with context edits, because the completed projection reads none
  before DE27.
- Decided (coordinator, 2026-12-01): seed anchors (a request's own
  `system_messages`) stay unchecked against the authorized tools for now, as
  before DE20, when the transcript has no system messages. Anthropic's native
  tool changes can then offer a tool that generation answers with
  `tool_unavailable`; the product template seeds such a declaration today.
  DE21 checks seed anchors like transcript anchors and fixes the product
  seeds.

## Carry onto DE19b

The review of the whole range on the DE19b base added three fixes with
failing-first tests: context reads refuse a conversation ID or cutoff outside
the positive safe integers with `TypeError` before Storage, so the Session
survives (`test_invalid_ids_refuse_before_storage`); an anchor that declares
one tool name twice faults before the provider; and task entry reads take any
positive safe-integer page size, as Storage does.


The pinned reference runner needs Node v26.13.0, which this host lacks. The
expected views come from the Pi tests' own assertions, not from a new pinned
capture. A pinned `context-heads` capture already exists (DE01).
