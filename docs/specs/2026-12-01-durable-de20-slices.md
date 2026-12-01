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
| DE20b | Named system sections and tool deltas: replay, minimal patches, order rewrites and the post-head baseline (Pi `prompt.ts` `planSystemEntries`). | Planned |
| DE20c | Generation prepares its request from the derived context at its cutoff. System messages become request anchors. Malformed correlations fail before the provider. | Planned |
| DE20d | Raw-history entry reads for tasks, stable across compaction (U48). | Planned |

## DE20a acceptance

`tests/durable/test_context_derivation.py` ports the `harness-context` cases to
native messages and runs each over Memory, SQLite and a reopened SQLite store:
whole transcript without a head, excluded stop reasons with raw entries kept,
self heads and summaries, the newest edit per target, positional system
messages and call-order results, every baseline case (late baseline, after a
compaction, omitted, replaced, retained and after another system message),
missing results after a fork, stray results after a head, cutoff reads equal
to a fork at each entry, invisible cutoffs, an interleaved user/tool
transcript across edits and a reset, and the refusals.

Pi's incremental range cache (`readContextFrom`, `advanceRange`, retention of
kept ranges) has no native counterpart. It changes cost, not the view.

## Left out

The pinned reference runner needs Node v26.13.0, which this host lacks. The
expected views come from the Pi tests' own assertions, not from a new pinned
capture. A pinned `context-heads` capture already exists (DE01).
