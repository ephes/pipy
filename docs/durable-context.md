# Durable conversation context (DE20)

A durable conversation stores its transcript as append-only entries. The model
context is **derived** from those committed entries. Nothing in it is stored
separately, so a read at any visible entry gives the same view a fork at that
entry starts with. The derivation follows Pi 1.5.0 `harness/context.ts`
(pin `f9a26365`). Code: `src/pipy_harness/native/durable/context.py`.
[Work orders](specs/2026-12-01-durable-de20-slices.md) ·
[Generation](durable-generation.md)

## Entries that shape the context

| Entry field | Effect |
| --- | --- |
| `model` | Canonical transcript messages (user, assistant, tool result, system) the entry contributes. |
| `head` | Makes the entry a **head marker**. `"self"` resolves to the entry's own ID (a reset); an earlier ID keeps the history from there (a compaction summary). |
| `edits` | `{target, action: "omit"}` drops the target's messages, `{target, action: "replace", messages}` substitutes them. |
| `kind` | `pi.system` marks the entry that writes system sections and tools; other kinds are not interpreted. |

## Derivation

1. **Bounds.** The tail is the newest visible entry, or the requested cutoff
   `at`. A cutoff that is not visible from the conversation fails with
   "Entry … is not visible from conversation …". A conversation ID or
   cutoff outside the positive safe integers raises `TypeError` before
   Storage is read, so the Session keeps working. The head marker is the
   newest visible marker at or before the tail.
2. **Range.** The visible entries from the marker's `head` (or transcript
   start) through the tail, oldest first. Fork ancestry is followed by the
   Storage scan.
3. **Active entries.** The marker, then the range's entries without a head.
   Without a marker, the whole range. Older markers in range drop out.
4. **Edits.** Per target the newest edit anywhere in the range wins, older
   markers' edits included. Edits before the range no longer apply.
5. **Contributions.** Each active entry's messages after its edit. Assistant
   messages that stopped early (`aborted`, `error`) keep their raw entry but
   contribute nothing. Pi also excludes `deferred`, a stop reason native
   messages do not have.
6. **Tool results.** Each assistant's results follow it in call order. They
   are matched by provider correlation ID among the messages before the next
   assistant; the first per call wins, and calls that share an ID (a store
   from before answers got unique ones) take theirs in turn. A result the history cut off is
   synthesized as an error result (`details: {"reason": "missing_result"}`,
   text "Tool result unavailable: history ends before this call completed.",
   request ID `pipy-tool-missing-<call id>`). A result without its call, for
   example after a head between a call and its results, is dropped.
7. **Leading system message.** The first system message moves to the front
   when only user messages precede it, or when it is the **baseline**: the
   first `pi.system` entry after the marker, or, without a marker, the first
   `pi.system` entry when no earlier entry carried a system message (in its
   own messages or an edit's replacement). An edit of the baseline takes
   away its baseline status, and a later entry does not take its place. A
   replacement system message still leads under the user-only rule. Every
   other system message stays where it was committed. While imported
   native history is active (a migrated store's seed entry, DE41, or a
   child's first copied row marked `imported` because its source's
   context was such history), no system message moves (DE44x): the
   ordinary loop wrote that history and keeps a later system message
   where it stands, as its native file does.

The view has the head marker, the active entries, each entry's contribution
and the ordered messages, system messages included.

The view at every entry of a conversation with edits, a reset, a summary and
missing tool results matches Pi 1.5.0 on Memory and SQLite after reopen.
[Pi comparison](specs/2026-10-19-durable-execution-evidence.md#context-at-every-cutoff)

## Named system sections and tools (DE20b)

In Pi, generation keeps the model's system prompt and tool set in
`pi.system` entries. DE20b provides the standalone planner; native generation
calls it when it has an agent source (DE21c). Replaying their system messages in order gives the sections and
tools in effect: a section value is set in place, `None` deletes it and a
re-addition appends it; tool removals and additions follow
`getCurrentTools`. `prompt.py` follows Pi 1.12.0 `harness/prompt.ts`.

`render_sections(sections, shown, report, cancelled)` renders the desired
sections in order. A section returning `None` is omitted. Tagged text (the
default) is wrapped as `<key>\n…\n</key>`. A section that raises keeps its
shown text, if any, and is reported; after cancellation the error propagates.

`plan_system_entry(view, desired, tools)` returns the `pi.system` draft to
append so that replay yields `desired` and `tools` in values, or `None`. The
exception is a declaration by another kind's system message, which can
reappear after a post-head baseline (see below):

- After a head marker with no later `pi.system` entry in context: one
  complete baseline with every section and tool in the desired order, which
  omits every retained earlier `pi.system` entry. It is written even when
  replay already matches.
- Otherwise the minimal patch of changed values, new sections and removals,
  with the changed tools, or nothing.

A changed tool declaration is removed and re-added. A section keeps the place
the model has it in, also when its text changes, and a tool keeps its place
unless its declaration changed; anything new, or back after a removal, comes
last. So the order may differ from the agent's until the next baseline, and an
order alone sends nothing (Pi 1.9). Up to 1.5 such a case sent the whole prompt
or every tool again. The request lists its tools in the shown order.
Duplicate tool names refuse. Native system messages have
no timestamp; Pi's planned entries carry the caller's.

As in Pi, the post-head baseline omits only `pi.system` entries. A section or
tool declared by another kind's system message stays in the replay. Suppose
a retained `pi.system` delta removed it: once the baseline omits that delta,
the declaration comes back, and the replay differs from the desired state. A
test pins this Pi behaviour.

## Generation requests (DE20c)

Generation prepares its request from the derived context at the
conversation's newest entry, which is recorded as the request's cutoff. The
newest head marker comes from the same transaction. The DE08 tool-round
index is validated and passed as `derive_context(..., rounds)`, a
native-only argument (Pi has no such index). It decides only which
assistant may claim an indexed result. An unedited indexed assistant takes
its round's results wherever they were committed, so a completed call keeps
its real result when another entry landed first. Per call, it falls back to
the window when its indexed result no longer contributes one, for example a
corrected result after an omitted stale one. Windows never claim an
indexed result. A round whose
assistant an edit omitted or replaced therefore gives its results to no
other call. Entry and message positions stay as committed.
System messages leave the history and become `ProviderSystemMessage`
anchors before the message they precede. Their replayed text becomes the
request's system prompt, so the ordinary cross-provider projection keeps
later messages in place where a model accepts them and collapses them
elsewhere. Without system messages in context, the task's original seed
prompt and anchors stand on every round, except for a generation with an
agent source, which then sends an empty prompt (DE21c). A later round's seed is the
previous request, whose anchors may be stale after a reset. Since DE21a seed
anchors are checked against the request's authorized tools like transcript
anchors (below), and product admission refuses a request template whose
anchors would fail that check with `UnsupportedDurableCapability`. A store
whose saved template predates that check still opens, but input and continue
admission refuse it with `incompatible` before any write, instead of
admitting a generation that would fault before the provider.
[DE21 work orders](specs/2026-12-02-durable-de21-slices.md)
The heads that DE19b inbox boundaries write select the range like any other
head marker, and a tool result whose call lies before that range is dropped.

Before any provider call, preparation refuses (the task faults with
"Durable generation is incompatible"):

- every derivation refusal above;
- a result whose tool name differs from its call;
- an anchor, derived or from the seed, positioned after the history's end;
- an unauthorized tool declaration in any anchor derived from the transcript
  or, without system messages in context, from the seed, including ones that
  a later message removes, because Anthropic's native tool changes send those
  too;
- a tool name that one anchor declares twice, because a leading anchor's
  additions are sent as written;
- a final replayed tool set (of the transcript anchors, or of the seed
  anchors when the seed has any) that differs from the authorized tools in
  order.
  Names the request hides or leaves undeclared are skipped, as every provider
  projection filters them. So a provider that loads tools from system messages never sees an
  unauthorized tool or misses an authorized one;
- an empty history.

With an agent source, prepare first appends the `pi.system` entries that
carry the agent's sections and offered tools (DE21c,
[Agent](durable-agent.md#generation-reads-the-agent-de21c)).

## Imported history (DE41)

A migrated store's first admission appends one seed entry of kind
`pipy.legacy.context` holding the imported branch's messages; it derives
like any entry without head. Its data may carry the imported compaction
summary: while the seed entry is active in the derived view, the request's
system prompt gets `"\n\n" + summary` appended, after the replay or the
seed prompt, as the ordinary loop appends its summary suffix. A head marker
past the seed ends it. `context_request(request, entries)` runs the same
derivation, checks and prompt state over records that are not stored;
migration uses it to prove a seed before writing it.
[Seeding](durable-legacy-migration.md#seeding-the-imported-history)

## Retry runs (DE19c)

A generation that an operator retry created (DE19c) works for the run it
retries, and its request must not see a run started later. Generation reads
its run link and passes a native-only `RunCut(boundary, owners)` to
`run_range(entries, cut)`: an entry counts when it is at or before the run's
committed placement boundary, or when one of `owners`, the retry chain's
generations and their tool tasks, appended it. Of those entries the newest is
the tail (the request's cutoff) and the newest head marker fixes the range, as
for an ordinary read; `derive_context` then runs unchanged. A head marker of a
later run is outside the cut and does not apply. Pi has no operator retry and
no such cut.

## Refusals

The native store keeps model messages as canonical trees. A message that does
not decode to a transcript message, an out-of-order or out-of-bounds range, a
marker whose `head` lies after the marker itself and a range without its
marker raise `ContextError` with a payload-free message. Pi does not check
these. Native refuses them so a corrupt transcript never reaches a provider.

## Reading

`read_session_context(session, conversation_id, at=None)` (and its async
form `aread_session_context`) reads on the Session line, like Pi
`readOnLine`. No commit falls between the head-marker lookup and the range
scan. This matters because a commit may store an entry ID minted before the
tail. `read_context(storage, conversation_id, at=None)` performs the same read
on an open Storage that receives no writes during the read, such as a
store reopened after its Session closed.
`derive_context(bounds, entries)` is the pure derivation. A task reads
through `TaskRuntime.context(conversation_id, at=None)`, which keeps the
range per conversation and scans only newer entries on the next read
(DE27f, Pi `readContextFrom`); see
[kept contexts](durable-document-history.md#kept-contexts-de27f). Pi's
`advanceRange` from publications has no native counterpart.
