# DE37 — Python codemode durable store, result mapping and output files

Target: Pi durable `v1.5.0` (`f9a26365568127461c47a07a37dcb42c140a3ac5`),
package `packages/durable`: `src/codemode/codemode.ts`
(`CodemodeStoreDoc`; the store read into `Start.store` in `execute`'s
first commit; `complete`, which stores the result and the store writes in
one commit; `decide` with `details`; `outcomeOf`, `textOf`; `RunState.
outputDir`, `outputFiles`, `outputDir`; `CodemodeNestedCall`,
`CodemodeToolDetails`, `started`, `finishRow`, `details`, `cut`;
`OUTPUT_LIMITS`; `CODEMODE_MODULE_VERSION`) and `src/codemode/output.ts`
(`formatResult`, `formatItems`, `joinAdjacentText`, `truncate`,
`saveImages`, `formatError`, `DEFAULT_MAX_OUTPUT_TOKENS`); tests
`test/codemode.test.ts` (the store, details, result-mapping and output
cases listed under each slice) and `test/codemode-checkpoints.test.ts`.
Plan row
[DE37 / DE36](2026-10-19-durable-execution-plan.md#milestone-c-full-workflows-python-codemode-and-host-facilities),
parity row P38 (globals and discovery with DE34; the rewindable fork/as-of
store, the atomic successful store and result, stable output and image
paths and limits). DE37d's evidence passes P38 at branch level; it closes
with the delivered revision's gates. Docs: [Python codemode](../codemode.md),
[durable tools](../durable-tools.md), and [durable forks](../durable-forks.md)
with [document history](../durable-document-history.md) (the store as a
rewindable, as-of document).

Builds on [the DE35 spec](2026-12-08-durable-de35-slices.md) (its
decisions 1–33, "DE35 decision n" below) and
[the DE36 spec](2026-12-08-durable-de36-slices.md) ("DE36 decision n").

Paths below are relative to `src/pipy_harness/native/`.

## What Pi does

1. **A durable store per conversation.** `pi.codemode.store` (conversation
   scope, `history: "rewindable"`, `fork: "asOf"`, initial `{values: {}}`,
   checkpointed after 64 deltas) holds what scripts `store()`. The first
   commit of a call copies its values into `Start.store`, so `load()` reads
   the values as they were when the script started, on every rerun. A fork
   at an entry sees the values as of that entry; historical reads
   (`snapshotAsOf`) and forks are unchanged by checkpoints.
2. **The outcome and the writes commit together.** `complete` stores the
   result and, only when the script succeeded and wrote something, applies
   its writes (deletes, then sets) in the same commit; a result already
   there is returned and nothing is applied, so a rerun after a cut writes
   once. A failed script, and every outcome `decide` stores (refusals,
   divergence), changes no value.
3. **What a script gets for a tool call (`outcomeOf`).** A tool with an
   output schema resolves with its structured value, also on an error
   result that carries one; a schema-less tool resolves with its text
   (`textOf`: the text blocks of its collapsed output, images left out).
   Any other error rejects with the schema-less tool's text, else its
   error diagnostics, else `Tool <name> failed`, and carries
   `properties: {structuredOutput}` when the result had a value; the guest
   sees it as `error.structuredOutput`.
4. **Details.** Every stored outcome carries `details.calls`: one row per
   tool call the script made, in call order (`id`, the name without the
   internal prefix, `args` compact JSON cut to 200 characters, `status`
   `running`/`ok`/`error`/`cancelled`, `durationMs`, `error` cut to 500);
   a row still running when the outcome is decided is `cancelled`. Rows are
   built from `onCall` and `callTool`, so a rerun rebuilds them from the
   replayed calls. `details.fullOutputPath` names the full output file
   when the text was cut.
5. **The result layout (`output.ts`).** A header ("Script completed" or
   "Script failed", "Wall time <s.s> seconds", "Output:"), the text items
   (`==> text N/M <==` when there are several), `console` lines in one
   `<console_output>` block, the returned value, on failure "Script
   error:" with the error and the calls already made, a note when
   `models.generateImages()` images were never shown; adjacent texts
   joined. Text past `min(max_output_tokens * 4, maxBytes / 4)` characters
   or the line budget is cut to its start and end with a warning, and the
   whole text is written to `output.txt`. Each image is written to
   `image-<n>.<ext>` (shown twice, saved once) with a label before it.
   The tool's output limits are 4 MiB and 100 000 lines.
6. **Output files are stable across reruns.** The run's output directory
   is recorded in `pi.codemode.run.outputDir` before any file is written
   (the recorded one, else a new `createTempDir("pi-codemode-")`); files
   have fixed names, so a rerun after a crash overwrites the same paths. A
   failed write, or no execution environment, becomes part of the text and
   never discards the result.

## What main already has

- **The durable tool (DE35b) and replay (DE36).** `pi.codemode.run`
  stores `{"output": [one text block], "isError"}`; the text is the
  ordinary layout (`codemode/result.py`) within `maxOutputTokens`;
  `start.store` is `{}` and a durable script's writes are dropped (DE35
  decision 23); `_outcome_of` is DE35b's part of `outcomeOf` (DE35
  decision 24), raising `ToolError` with `tool_error_text`; no details.
  DE36 adds replay, release and divergence, all through `_decide`.
- **The guest's store.** `codemode/prelude.py` `ScriptStore` (`store`,
  `load`, value and total limits, `store(key, None)` deletes) reports
  `StoreWrites` in the run's outcome (`ScriptOutcome.store_writes`);
  `deterministic.start_script(store=...)` passes the start's values.
- **The ordinary store.** `coding/codemode_store.py` and
  `repl/codemode_session_store.py`: `codemode-store` custom entries on the
  session branch, read root first, for the ordinary loop's codemode tool.
  No durable module reads or writes them; legacy import does not carry
  custom entries.
- **Documents.** `define_doc(..., history="rewindable", fork="asOf",
  checkpoint_when=...)` with `deltas_since_base` (DE27b's as-of reads and
  forks, `durable/forks.py`, `snapshot_as_of`).
- **Environment and output limits.** `ToolContext.env`
  (`durable/call_env.py`, DE32b) with `create_temp_dir(prefix)` and
  `write_file(path, data)`; `ToolRegistration.output_limits`
  (`OutputLimits`, DE33).
- **Images.** `ScriptImage` items in `ScriptOutcome.output`; native tool
  results with image blocks (DE33a/DE33g).
- Not on main: `pi.codemode.store`, the atomic store commit, `details`,
  error properties, Pi's output layout, output files and their directory.

## Slices

| Slice | Scope | Depends on | Status |
| --- | --- | --- | --- |
| DE37a | The durable store: `STORE_DOC` (`pi.codemode.store`, decision 1) in `durable/codemode_docs.py`; the first commit copies its values into `start.store` (decision 2); `_complete` commits the result with a successful script's writes as pending, and the receipt's commit applies them (`on_receipt`, decision 3); values stored as their JSON text and `store()` refusing surrogate code points in the prelude, with the host-Python matrix rerun (decision 4); no other outcome writes. Pi's store, fork and checkpoint cases. | DE36d | Implemented (branch `durable-de37a-1210`, [decisions](#de37a-decisions-2026-12-10)) |
| DE37b | The result mapping: Pi's `outcomeOf` complete from the stored nested output's diagnostics and bounded text (decision 6), `ToolError.structured_output` in the prelude and the outcome's `properties` on the wire (decision 7), `details.calls` on every stored outcome, rebuilt on a rerun (decision 8), `CODEMODE_MODULE_VERSION = 2` (decision 5); call-phase rejections keep their reason (decision 6); both fixtures rewritten and the host-Python matrix rerun (decisions 7, 15). | DE37a | Implemented on DE37c (branch `durable-de37b2-1210`, [decisions](#de37b-decisions-2026-12-10)) |
| DE37c | Pi's output: `durable/codemode_output.py` (`format_result`, decision 9), the registration's output limits, the recorded output directory and fixed file names (decision 10), images saved and labelled (decision 11), `details.fullOutputPath`, the stored result's image blocks; timeout and expiry outcomes in Pi's form (decision 12). | DE37b | Implemented before DE37b (branch `durable-de37c-1210`, [decisions](#de37c-decisions-2026-12-10)); DE37b adds `details.calls` |
| DE37d | Evidence and docs: the pinned comparison `codemode-output-v1` of `formatResult` (decision 13), the native fixture rewritten, the declared differences, the store, result and output sections of the docs; P38 passes at branch level. | DE37c | Implemented (branch `durable-de37d-1210`, [decisions](#de37d-decisions-2026-12-10)) |

Order: a, b, c, d, each after the one before, each about one worker run.
DE37a needs all of DE36 (DE36d): "a rerun after a cut writes once" needs a
rerun that completes (DE36b), divergence outcomes must change no value
(DE36c), and decision 15 rewrites DE36's `codemode-replay-v1`, which
DE36d creates. So every DE37 slice finds both fixtures in place. a, b and c all change `_complete`/`_decide` in
`durable/codemode_journal.py`, so they do not run in parallel. The DE35
outline cut DE37 into two slices (a: store; b: output, mapping, details);
this spec splits its b into DE37b (what the script sees, which changes the
prelude and the module version) and DE37c (what the model sees), and adds
DE37d for the comparison and docs, because the prelude change carries a
fixture rewrite and a host-Python matrix of its own.

### Pi's cases by slice

| Pi case | Slice |
| --- | --- |
| keeps store() values per conversation, as of a fork's entry | DE37a |
| checkpoints the codemode store after 64 deltas without changing historical reads or forks (`codemode-checkpoints.test.ts`) | DE37a |
| keeps task-scoped documents as deltas until their task retires (`codemode-checkpoints.test.ts`) | DE37a (the store's neighbours, already true) |
| rejects a failed tool call with its error text and structured output | DE37b |
| resolves a schema tool's error result that carries its value, and rejects one without with its text | DE37b |
| resolves a schema-less tool with its text, as its declaration says, also when it returned images | DE37b |
| lists the script's tool calls in its result's details | DE37b |
| lays out text items, console lines, and the returned value under a header | DE37c |
| cuts text past the token budget to its start and end, with the full text in a file | DE37c |
| keeps a result inside the tool's output limits whatever max_output_tokens says, spilling the rest | DE37c |
| writes the result's files to the same paths when it reruns after a crash | DE37c |
| saves images to files and names them next to the image | DE37c |
| resolves the built-in read with an image's block, which image() shows, and with a text file's text | DE37c |
| reports a failed script with its error and the calls already made | DE37c |
| times a script out across a restart, without admitting new calls | DE37c (the stored form; DE36a has the behaviour) |

### Items earlier slices deferred to DE37

| Deferred item | From | Slice |
| --- | --- | --- |
| The durable store; `start.store` is `{}`, writes dropped | DE35 decision 23 | DE37a |
| Error `properties`, image blocks in `outcomeOf` | DE35 decisions 10, 24 | DE37b |
| `details` (call rows), Pi's `output.ts`, output files, images | DE35 decision 23 | DE37b, DE37c |
| Code Mode `image()` of a `read` image (U53's open cell) | DE33g evidence | DE37c |
| Code mode's script-facing discovery in P38 | DE34e evidence | DE37d (P38 evidence with DE34's) |
| "Replace custom-entry-only durable path" | plan row | DE37a (decision 2) |

### Overlaps

| Area | Other work | Who takes what |
| --- | --- | --- |
| Ordinary codemode (`codemode/result.py`, `coding/codemode_store.py`, `repl/codemode_session_store.py`, the session tool) | CM1, done | Unchanged. The durable output is a new module (decision 9); the ordinary store stays on custom entries for the ordinary loop. |
| Prelude and worker | DE35a | DE37a changes the prelude's `store()` (the surrogate refusal, decision 4, also for the ordinary tool); DE37b changes it again (`ToolError.structured_output`) and the reply's outcome; nothing else. |
| Forks, as-of reads, checkpoints | DE27b, done | Used, not changed. |
| Environment, output limits, image results | DE32b, DE33 | Used, not changed. |
| `models.generateImages()` and its "not shown" note | DE38b | DE37c ports the note with a count that stays 0 until DE38b feeds it. |
| Host installation, MCP `codemode` exposure | DE38c | Not touched. |

## Design decisions

Decided here without an owner question; a later slice that changes one
records why. Numbered from 1 for this spec.

1. **The store document is Pi's.** `STORE_DOC = define_doc(
   "pi.codemode.store", 1, "conversation", lambda: {"values": {}},
   history="rewindable", fork="asOf", checkpoint_when=lambda _v, _o, info:
   info.deltas_since_base >= 64)`.
2. **The start pins the store, and the durable tool reads only it.** The
   first commit reads `STORE_DOC` of the call's conversation and copies
   its `values` into `start["store"]` in the same commit that pins the
   start; reruns pass `start["store"]` to the run (DE35b already does).
   The durable tool never reads or writes `codemode-store` custom entries,
   and the ordinary loop never reads `pi.codemode.store`: the two stores
   are separate, as the two tools are. This is the plan row's "replace the
   custom-entry-only durable path".
3. **The writes land with the receipt.** Pi applies a successful
   script's writes in the commit that stores its result. Natively the
   result lands in the codemode call's `RUN_DOC` before the harness runs
   `afterTool` and saves the call's receipt, and between the two a
   conversation abort (`settle_aborted_tool` sees no receipt and settles
   the call interrupted) or a kill that uses up the restart budget
   (`_Tool.execute` stores a restart-limit error) would leave the
   writes in the store while the model is told the call did not
   complete. So the store follows the receipt instead: `_complete`
   commits, once, the result together with the successful script's
   writes as pending (`pendingWrites` in `RUN_DOC`; if `result` is there,
   it returns it and changes nothing), and the writes are applied to
   `STORE_DOC` (deletes, then sets) in the commit that saves the call's
   receipt, through a registration hook DE37a adds (`on_receipt(tx,
   completed)`, called by `_Tool.receive` in its receipt transaction;
   `completed` is true only when the codemode port returned normally
   with a valid native result, as `_Tool.run` saw it before `afterTool`,
   and `_Tool.run` passes that provenance to `_Tool.receive` explicitly;
   a port exception, an invalid result, and a port-raised
   `ToolArgumentError` that the executor turned into a
   `malformed_arguments` outcome are not completions, and a hook that
   changes the status changes nothing about it: a returned success
   rewritten to an error by `afterTool` still applies the writes (the
   script succeeded; hooks change what the model sees), and a raised
   argument error rewritten to a success does not). Codemode's hook applies `pendingWrites` only when `completed`
   is true; a failed receipt never publishes them. The receipt is saved after
   `afterTool`, so hooks act as on any completion and nothing bypasses
   them; an abort or a restart-limit ending before the receipt leaves the
   store unchanged, matching what the model sees. A rerun after a cut
   before the receipt returns the stored result through the ordinary
   path (DE35b), and the receipt then applies the writes once. `_decide`
   never stores writes. Pi's single commit becomes the receipt's (a
   declared difference: the writes become visible with the receipt, not
   with the script's result).
4. **Values are stored as their JSON text.** The run already hands the
   guest each value as the text `store()` writes (`store_json`, the
   host's `_store_snapshot`), and the guest tells `1` from `1.0` and
   `0.0` from `-0.0`, while durable JSON either refuses a value the guest
   accepts (an integer beyond 2^53) or treats numerically equal values as
   unchanged (a document set from `1` to `1.0` keeps `1`). So
   `STORE_DOC`'s `values` and `start["store"]` map each key to the
   normalized JSON text `_store_change` (`codemode/host.py`) already
   computes for it: the guest's text parsed and written again with
   `store_json`. Normalizing keeps int against float, the sign of zero
   and integers of any size, and it is what any `load()` of the guest's
   text returns (a dict whose keys `1` and `"1"` become one JSON key is
   `{"1": <last>}` for the script's own later `load()` in the same run
   too). `StoreWrites` keeps this text beside the value, and the run takes
   these texts as its snapshot unchanged (a host-side parameter of
   `start_script`). **The domain is strings without surrogate code
   points, checked in the guest.** A Python string can hold surrogate
   code points (alone, or two adjacent ones that are not one character),
   and none of them survives the wire as written: the encoder escapes
   them, the host's decoder merges an adjacent pair into one astral
   character and scrubs a lone one to U+FFFD (DE35a), so a key or value
   could change and two distinct keys could arrive as one before any
   host-side check could see it. DE37a therefore makes the prelude's
   `store()` refuse, before anything is recorded or encoded, a key or a
   value's JSON text that holds a code point in U+D800–U+DFFF (`ValueError`
   "store() keys and values cannot hold surrogate code points", which the
   script can catch). This changes `prelude.py` and so the fingerprint:
   DE37a reruns DE35c's host-Python matrix (DE35 decision 33) and DE37b
   reruns it again for its own prelude change. The ordinary codemode tool
   shares the prelude and gets the same refusal, which fixes the same
   loss in its custom-entry store. Within that domain the wire is
   lossless, text equality is exact, every value `store()` accepts is
   stored as a `load()` of it reads it, and no write can fail the commit.
   A version-1 start's `store` is `{}` and decodes (its rerun's outcome
   is decision 5's). DE36's
   tests that write `start.store` directly write texts from DE37a on.
   Pi's document holds JSON values; the text form is a declared
   difference that forks and as-of reads do not see (they return the same
   texts as of the entry).
5. **Module version 2.** DE37b changes what a replayed tool call hands
   the script (error properties, Pi's message order), so a call started
   under version 1 is refused on its rerun with the stored version
   message (the plan's "module upgrade outcome"). The number is pipy's own
   counter (DE35 decision 13); that it equals Pi's is a coincidence.
   DE37a changes nothing a script sees from stored results, so it keeps
   version 1; its upgrade outcome comes from the fingerprint instead.
   DE37a changes `prelude.py` (decision 4), whose hash is in the
   fingerprint, so a call interrupted under DE36 whose start recorded its
   fingerprint is refused on its rerun by DE36's fingerprint gate ("The
   script cannot resume: the sandbox changed since it started (<old> ->
   <new>).", stored once, nothing run); one whose fingerprint was never
   recorded records the new one and replays with its empty store. DE37b
   changes the fingerprint again and raises the version, so a DE37a
   start is refused by both; the version check comes first (DE35).
6. **`outcomeOf` complete.** As Pi's pinned `outcomeOf`: a structured
   tool resolves with its structured value, also on an error result that
   carries one, else, on success, with `None`. **Harness-written
   errors** are decided on the final result: a result that is still an
   error after `afterTool` and is a call-phase rejection, has a stored
   `ending` other than `completed`, or has no stored output at all
   (`fallback_result()`, `held_result()`). Such an error never resolves,
   even when an `afterTool` hook (which `_Tool.run` runs with
   `code=None` for a tool that raised) added a schema-valid value the
   stored output kept: Pi drops its `structuredOutput`. A final result
   that `afterTool` turned into a success is an ordinary success and
   resolves from what is stored: after `_reject` the stored output keeps
   no structured value (`_stored` drops it for a harness code), so a
   structured tool resolves with `None`; after a port-raised
   `ToolArgumentError` (the `code=None` path) a schema-valid value the
   hook added is validated and kept, so a structured tool resolves with
   that value; a schema-less tool resolves with its bounded text in both
   cases. A
   schema-less tool's
   value is its text (`textOf`: the text blocks of its output joined by
   newlines, images left out), on success and as the error's property.
   Any other error rejects with a message: the schema-less tool's text,
   else its error diagnostics joined by newlines, else `Tool <name>
   failed` (replacing DE35b's `tool_error_text`), with `properties:
   {"structuredOutput": value}` when there is a value (a structured
   tool's value, or a schema-less tool's text; never image blocks).
   `NestedToolResult` does not carry these values: `returned()` projects
   the stored native output into model-facing text, with the diagnostics
   inside `<harness>` text. DE37b therefore reads them from the stored
   nested output itself (`read_native_tool_output` of the nested-call
   document's `output`) and adds three fields. `disposition` carries the
   provenance the mapping decides on, since text, diagnostics and value
   can be the same for an ordinary error and a harness-written one:
   `"ok"`, `"error"` (an ordinary error result) or `"harness"` (a
   harness-written error as defined above), set by `returned()` from the
   stored call-phase diagnostic (DE24e2d), the runtime path's `rejection`
   field and the `ending` of the final result, and
   `"harness"` by `fallback_result()` and `held_result()`. A runtime
   argument rejection is harness-written as well: a `ToolArgumentError`
   raised inside a tool port bypasses `_reject` (the executor turns it
   into a completed error with `malformed_arguments`), and `afterTool`
   may still add a schema-valid value and rewrite the text. For a nested
   call, `_Tool.run` records the executor's original argument error as
   `rejection: {"code": "invalid_arguments", "message": <the executor's
   text>}` before `afterTool` runs (`_reject`'s call-phase rejections
   need no such field since DE24e2d, see below). `returned()` checks the
   final result first: only when it is still an error does a call-phase
   rejection or this path's `rejection` make the disposition `"harness"`
   and its message the script's message, for every tool, whatever text
   the hook wrote; a final success is `"ok"` whatever either says, live
   and on replay. The stored
   abort path is harness-written too: `_store_ended`
   (`durable/tool_execution.py`) writes an aborted, interrupted or
   abandoned child's result into `NESTED_CALL_DOC` with `ending:
   completed`, no `rejection`, and the Harness's `aborted`,
   `interrupted` or `abandoned` diagnostic. DE37b makes it record
   `ended: {"code": <that code>, "message": <the diagnostic's text>}` in
   that stored output (an optional field like `rejection`), so
   `returned()` sets `"harness"` from it and the message is that text
   (it may say the tool already took effect). The other two
   `returned()` fills are
   `error_messages` (the error diagnostics' messages, and for a result
   whose stored `ending` is `interrupted`, or whose `recovery` holds a
   reason such as a restart limit, the message the model-facing
   projection derives from those fields, e.g. that the tool may already
   have taken effect; such a result can have empty text and no
   diagnostics, and the script must not get `Tool <name> failed` for it)
   and `script_text`
   (the `textOf` text: the stored result's `content.value` when it has no
   blocks, which is how a plain native text result is stored, else its
   text blocks joined by newlines), so live and replayed calls map from
   the same stored values. `script_text` honours the output limits stored with the
   result (the tree's `limits`, DE24e2): it is `bound_text(text,
   limits)`'s content, so the stored retention policy (head, tail or
   both) decides what a script sees, as it decides what the model sees.
   `output_value`'s block branch does not bound block texts (DE25), so
   DE37b does not use it. The diagnostics are read apart and are not
   bounded by it. The model-facing projection is unchanged.
   Pi's case "permission denied" (a schema-less error whose text is the
   message) and a structured tool's refusal without a value (message from
   the diagnostics) pin both paths.
   **Call-phase rejections keep their reason** (rewritten for DE24e2d,
   2026-12-09). Pi's harness writes a rejection decided before the tool
   runs (a `beforeTool` block, an unavailable tool, invalid arguments)
   with an error diagnostic carrying its message, so a script gets that
   message whatever the tool's schema. Since DE24e2d native `_reject`
   stores the same shape for model-issued and nested calls: version 2
   output with an empty text and one coded `error` diagnostic (`blocked`,
   `tool_unavailable` or `invalid_arguments`), its message shortened to a
   diagnostic's budget, kept only while every `afterTool` hook left the
   result an error
   ([DE24e2d decisions](2026-12-02-durable-de24-slices.md#de24e2d-decisions)).
   So `_reject` needs no `rejection` field. How `returned()` tells such a
   rejection apart (a tool may report the same codes) and how it maps
   rejections stored before DE24e2d (message as text) is DE37b's
   decision; the runtime `ToolArgumentError` path and the ending-based
   cases above are unaffected.
   `returned()` fills `error_messages` from the
   rejection ahead of the other
   error diagnostics, live and replayed alike. Precedence follows Pi
   (pinned revision): for a call-phase rejection that is still an error
   after `afterTool`, Pi's `afterHarnessResult` drops the result's
   `structuredOutput` (for a schema-less tool, its text), so the script
   gets the rejection diagnostic even when the hook rewrote the text. The
   message's order is therefore, for every tool: a call-phase
   rejection's reason; else, for any stored `ending` other than
   `completed` (`interrupted`, a restart limit, and `failed`, the native
   ending of a tool that raised), the text the projection derives from
   the ending (`ending_text()`, `durable/tool_output_values.py`), which is
   the authoritative cause (a tool that raised or was interrupted may
   have retained progress text, and that text must not hide the cause or
   that the tool may already have taken effect); else
   the schema-less tool's text; else the other error diagnostics; else
   `Tool <name> failed`. **The property, by schema** (Pi's `outcomeOf`
   over the final result): a schema-less tool's error always carries
   `structuredOutput`, its bounded text for an ordinary error and `""`
   (`textOf` of the dropped value) for a harness-written one, so retained
   progress or hook-rewritten text is never exposed; a structured tool's
   error carries its value only when it has one and the error is not
   harness-written, else no property.
   **Nested calls without a stored output keep their reasons.**
   `fallback_result()` (a child that faulted, was orphaned or ended
   without a result) and `held_result()` (a held child) carry their
   reason only as text and bypass `returned()`. DE37b fills
   `error_messages` on those two paths with that text, so the script's
   message is the fault, orphan, end or hold reason (as DE35b passes it
   today and Pi supplies it as a diagnostic), not `Tool <name> failed`;
   they are harness-written, so the property rule above applies. Since
   DE24e2d (note above) a rejection's reason is the stored coded
   diagnostic, which the model reads in its `<harness>` block. Pinned
   separately: a structured and a schema-less tool blocked by `beforeTool`,
   with a reason longer than a harness diagnostic's room (over 300
   characters), reject the script's call with the whole `Tool call
   blocked: <reason>`, and one with a reason over `DIAGNOSTIC_CHARACTERS`
   with the reason as the stored diagnostic shortened it (DE24e2d
   decision 4); the same tools executed and returning an error
   without text or value reject with `Tool <name> failed`; with an
   `afterTool` hook that rewrites a blocked result's text and keeps it an
   error, both scripts get the original rejection reason, live and after
   a SIGKILL replay; the schema-less tool's `structured_output` is `""`
   and the structured tool's error has none.
7. **Properties on the wire and in the guest.** `Outcome` gains
   `properties` (a JSON object, default none); the deterministic reply
   carries it, within the pinned `reply_bytes` (DE36 decision 9): a
   reply whose encoding with its properties exceeds the limit becomes
   the encoder's existing size-limit `ToolError`, without properties,
   exactly as an oversized reply does today, and since the limit is
   pinned a replay gives the same; the prelude's `ToolError` gets attribute
   `structured_output` set only when the outcome has the property, and
   `PendingCall.result()`, which today caches only `str(exc)` and raises
   a fresh `ToolError`, caches the message with the property's presence
   and value, so the first and every later `.result()` of a submitted
   call raise a `ToolError` with the same `structured_output` (Pi's
   `error.structuredOutput` is absent otherwise). A global's error has no
   properties. This changes `prelude.py` and so its hash in the
   fingerprint: DE37b reruns `codemode-journal-v1` (and DE36's
   `codemode-replay-v1`) and DE35c's host-Python matrix (DE35 decision 33).
8. **Details rows.** Built as Pi's: a row on `_on_call` of a tool call
   (`status: "running"`), recorded before `_on_call`'s stop guard, so a
   call the guest sent together with `done` (handed over after the stop
   was set, DE36 decision 4) still gets its row and is reported
   `cancelled` without a child; and because the deterministic dispatcher
   drops queued `HostCall` events when a timeout or protocol error ends
   the run without `done`, the rows are completed from the run's own
   record of every call it accepted (`ScriptRun` keeps them host-side
   with their ids), so an accepted call that never reached `_on_call`
   is listed `cancelled` too, finished when the keyed call returns, or, for
   a call refused locally (DE35 decision 29) or answered from a recorded
   refusal on a replay (DE36 decision 2), when that refusal is delivered
   with status `error` and the refusal text. A returned call's status is
   `error` for an error result even when the script got a value, `ok`
   otherwise; `error` is cut to 500; `args` compact JSON
   (`json.dumps(..., separators=(",", ":"), ensure_ascii=False)`) cut to
   200 with `...`; the internal `pi_codemode__` prefix (DE34c) dropped
   from the name; rows sorted by id, running ones reported `cancelled`;
   stored with every outcome, `_decide`'s included. Cuts count code
   points, Pi counts UTF-16 units (a declared difference for astral
   characters). `durationMs` is measured by the attempt around the keyed
   call (the native nested result carries no duration); on a replay it is
   the time to reattach.
9. **Pi's layout in its own module.** `durable/codemode_output.py` ports
   `output.ts`: `format_result(outcome, *, generated_images, wall_ms,
   max_output_tokens, calls, limits, write)` returning the content blocks
   and `full_output_path`. `codemode/result.py` (the coding agent's
   layout, which the ordinary tool keeps) is not changed. Lengths are
   counted as Pi counts them (UTF-16 units for the budget, so an astral
   character counts twice) and lines split on `"\n"`; the cut keeps Pi's
   head and tail arithmetic. Wall time is `now - startedAt` of the call's
   clock (including time the call was interrupted, as Pi).
   **Limits are native.** Pi's tool declares 4 MiB and 100 000 lines and
   budgets `min(max_output_tokens * 4, maxBytes / 4)` UTF-16 units for
   the whole cut text, split evenly between its head and its tail, and
   `(maxLines - 100) / 2` lines at each end. Native tool output is bounded
   at 50 KiB (51 200 UTF-8 bytes) and 2000 lines (`OutputLimits` may lower
   that bound, not raise it) and a `ToolExecutionResult` text at 65 536
   characters. The durable codemode registration declares no
   `OutputLimits` (the native bound applies) and `format_result` runs
   Pi's formula over that bound: 12 800 units in all, 6 400 at the head
   and 6 400 at the tail, and 950 lines at each end. A UTF-16 unit is at
   most 3 UTF-8 bytes (a BMP character such as CJK; an astral character
   is 2 units and 4 bytes), so the kept text is at most 38 400 bytes and
   1900 lines. **Fixed parts are bounded first.** As Pi's formatter, the
   cut and the spill apply to the body (items, console, value, error,
   calls), and the header ("Script completed" or "Script failed", the
   wall time, "Output:") is prepended whole afterwards; `output.txt`
   holds the body. The fixed parts are what the cut does not touch: the
   header, the image labels, the cut warning, the full-output line and
   decision 11's "more images" line.
   Each fixed part is exactly one line: an error text inside one has its
   lone surrogates replaced by U+FFFD (an environment's error, over the
   remote wire, may hold them), its line breaks and other control
   characters replaced by spaces, and is cut to 200 units with `...`; a path is never cut, and decision 10 admits
   only an output directory whose path is at most 512 UTF-8 bytes without
   control characters, so every shown path is whole and usable. At most
   16 images are shown (decision 11), so the fixed parts are at most 22
   lines and well under 16 KiB. With `P = min(max_output_tokens * 4, 51
   200 / 4)` (Pi's formula over the native bound), the head and tail
   budgets are `min(P // 2, (51 200 - F) // 6)` units each, where `F` is
   the UTF-8 size of the fixed parts joined into the final text, each
   block separator counted, and `min(950, (2000 - L) // 2)` lines each,
   where `L` is the fixed parts' line count with the separators; both are
   positive for any script and any `max_output_tokens` of at least 1.
   **Cuts never split a character.** Where a head's end or a tail's start
   falls between the two units of an astral character, the cut moves
   inward (the head keeps one unit less, the tail starts one unit later),
   so the kept text is valid UTF-8 and the native bound's strict encoding
   never sees a lone surrogate. Pi's `truncate` slices JavaScript strings
   at the unit and can keep half a pair; DE37d's comparison projects that
   case (Pi's lone half dropped before comparing) as a declared
   difference. So the assembled result always fits 51 200 bytes, 2000
   lines and 65 536 characters, the native truncation never cuts it a
   second time, and every cut attempts to spill the whole body to
   `output.txt` (decision 10 says what a failed spill shows). With Pi's default
   `max_output_tokens` (10 000, 40 000 characters) a native result is cut
   sooner than Pi's: a declared difference. The native bound stays
   (coordinator decision, 2026-12-09; see "Recorded decisions").
10. **The output directory is recorded before any file, once per
    attempt.** The first `write(name, data)` of an attempt resolves the
    directory and the attempt keeps the result, failure included, for all
    its later writes (as Pi's writer does), so an attempt creates at most
    one directory. Resolving reads `outputDir` from `pi.codemode.run`; if
    none, it creates
    `env.create_temp_dir("pi-codemode-")` and commits `outputDir` unless
    another value is there (which then wins; the created directory stays
    empty, as Pi's). Files are `output.txt` and `image-<n>.<ext>` (`.png`,
    `.jpg`, `.gif`, `.webp`, else `.bin`), written with `env.write_file`,
    overwritten on a rerun. No environment: "no execution environment";
    a failed write: its error text, in the label or the full-output line.
    A created directory whose path is over 512 UTF-8 bytes, holds a
    control character, or does not encode as strict UTF-8 (a lone
    surrogate) is not recorded or used: every write of the
    attempt fails with "output directory path is not usable" (decision 9
    shows paths whole), and no second directory is created.
    Output directories are never deleted, as in Pi (coordinator
    decision, 2026-12-09).
11. **Images.** A script's `ScriptImage` items become image blocks of the
    stored result, each after a text label `[Image saved to <path> (<mime>, <n> bytes)]` (or
    `[Image (<mime>, <n> bytes) could not be saved: <error>]`); an image shown twice is saved once; images follow
    the cut text when the text was cut. The stored result holds the image
    data, as Pi's does; the tool result returned to the model carries the
    blocks (native `ToolExecutionResult` blocks, DE33). At most 16 images
    are shown (the first 16 in output order); the guest allows up to
    100 000 output items, and a label per image would not fit the native
    bound. Every image is still written to its file; past the 16th, one
    line `[<n> more images: <s> saved to <dir>, <f> could not be saved]`
    replaces their labels and blocks, counting successful and failed
    writes apart (without an environment all of them fail).
12. **Timeouts and expiry.** A live timeout is a failed script ("Script
    timed out: <message>" with the calls made); a deadline that passed
    while the call was interrupted is DE35b's stored refusal, in Pi's
    shape (its `details` with DE37b's, DE37c decision 29), without a worker, a new call or an output
    directory. A refusal's or divergence's result has no header (Pi's
    `errorResult` is the text alone).
13. **A pinned comparison of the layout.** `formatResult` is pure but for
    `write`, so DE37d captures Pi's `formatResult` over JSON inputs
    (`CodemodeResult` values with text, console, images, values, the four
    error kinds, budgets that cut by characters and by lines, failed and
    missing writes) with a recording `write`, as reference phase
    `codemode-output-v1`, and compares native `format_result` over the
    same inputs; the wall time is an input. Pi's script-level cases stay
    native (Python scripts), as DE35c's fixture (DE35 decision 30).
14. **No session change.** `durable/scheduler.py` and
    `durable/session_core.py` are not changed; the store is an ordinary
    document of the conversation.
15. **Every slice refreshes the fixtures it moves.** Each DE37 slice
    changes files in the closures of `codemode-journal-v1` and DE36's
    `codemode-replay-v1` (`durable/codemode_journal.py`,
    `durable/codemode_docs.py`, later `durable/tool_nested.py`,
    `codemode/prelude.py`, `durable/codemode_output.py`) and their
    expected values (DE37a a pinned `store` and the fingerprint, DE37b
    details, properties and the fingerprint, DE37c the stored output's
    form). Each rewrites
    both fixtures (DE35 decision 31) and rehashes their manifests in the
    same change, and updates the declared differences it changes
    (DE35c's `result-and-store` is narrowed by DE37a and retired by
    DE37c, `error-properties` retired by DE37b, `module-version` updated
    by DE37b). DE37a and DE37b, which change the prelude, also each
    rerun the host-Python matrix (DE35 decision 33). Every other fixture
    manifest that pins a file a DE37 slice changes (DE37a's
    `durable/tool_execution.py` for `on_receipt`, DE37b's
    `durable/tool_execution.py` and `durable/tool_values.py` for the
    `rejection` field, `codemode/host.py` for the store texts) is rehashed
    in the same change.

## DE37a acceptance

`tests/durable/test_durable_codemode_store.py` against the real runtime,
Memory and SQLite (SQLite with a reopen between steps):

- **Per conversation, as of a fork.** Pi's case in Python: `store("k", 1);
  return load("k")`, then `return [load("k")]` sees `[1]`; a fork at the
  first input sees `[None]`; a write in the fork is not seen by the parent
  and the reverse.
- **Checkpoints.** Pi's checkpoint case on the store document: 64 deltas,
  a checkpoint at the 65th, `snapshot_as_of` at the 32nd entry and a fork
  there unchanged.
- **Atomic with the receipt.** SIGKILL after the result's commit and
  before the receipt (the hook blocks after the kill): the store is
  unchanged; the rerun returns the stored result without a worker, runs
  `afterTool` as on any completion (a redacting hook's output is the
  same with and without the kill), and the receipt applies each write
  once. The same kill with the restart budget exhausted: the call ends
  with the restart-limit error and the store is unchanged. A
  conversation abort that lands between the result's commit and the
  receipt (test hook): the call settles interrupted and the store is
  unchanged. A fault injected after `_complete` and before the port
  returns (the port raises): the receipt is a harness failure and the
  store is unchanged. A successful script whose result an `afterTool`
  hook rewrites to an error: the writes are applied with the receipt; a
  port-raised `ToolArgumentError` (test hook) rewritten to a success by
  a hook: no writes. A cut at the receipt's own commit: a commit that
  rolls back leaves neither receipt nor writes (the reopen returns the
  stored result and the next receipt applies them once); a receipt that
  committed but whose acknowledgement was lost wins on reopen and the
  writes are not applied again. SIGKILL after the script ended and
  before the result's commit: the rerun replays (DE36) and the writes
  land once; a failed
  script, a diverged rerun, a fingerprint, version or deadline refusal
  change no value.
- **Exact values.** A key set to `1`, then to `1.0`, then `0.0`, then
  `-0.0`, and one set to `2**60 + 1`: each later call's `load()` returns
  the value as written (type and sign included), on Memory and after a
  SQLite reopen. `store()` with a key holding a lone surrogate, with a
  key holding two adjacent surrogate code points (`"\ud83d\ude00"` as two
  code points, next to a key holding the one character U+1F600), and with
  a value holding either, raises in the script before anything is
  recorded; the script that catches it and stores the U+1F600 key keeps
  exactly that key. A dict with keys `1` and `"1"` is stored as the
  normalized text and a later `load()` equals the same run's own.
- **Upgrade.** A start written by DE36 with its fingerprint recorded,
  reopened under DE37a: the fingerprint refusal is stored once, nothing
  runs; the same start without a recorded fingerprint replays with an
  empty store.
- **Pinned on start.** A value written by another call between a call's
  start and its rerun is not seen by the rerun's `load()`.
- **Separate from the ordinary store.** No `codemode-store` custom entry
  is written; the ordinary session store test stays green.
- **Fixtures.** Both codemode fixtures rewritten and rehashed (decision
  15).

## DE37a decisions (2026-12-10)

Implementation choices, recorded without an owner question:

16. **The hook runs only from `_Tool.run`'s receipt.** `ToolRegistration`
    gains `on_receipt(tx, completed)` (not part of the descriptor).
    `_Tool.run` sets `completed` after the port returned and its result
    passed `match_result` and `native_tool_output`, as
    `not outcome.malformed_arguments`, before `afterTool`, and passes the
    hook and `completed` to `_Tool.receive`, which awaits the hook after
    `output.update(saved)` in the receipt's commit. Every other receipt
    (recovery's interrupted or restart-limit receipt, a blocked or
    rejected call) is written without the hook, so it is never a
    completion. Reason: the provenance is known only on that path, and one
    explicit parameter keeps the other paths unchanged.
17. **`pendingWrites` is `{"deleted": [...], "set": {key: text}}`** in
    `pi.codemode.run`, which retires with the call. The hook
    (`codemode_docs.apply_store_writes`) reads it with `peek_doc` and
    applies it to `tx.doc(STORE_DOC)`'s `values`, deletes then sets. A
    receipt is saved once (a committed receipt refuses a second), so the
    writes apply once; a receipt commit that rolls back takes them with it.
18. **The pin reads the store without creating it.** The first commit
    reads `STORE_DOC` with `peek_doc` and builds the start inside that
    commit (`_start_of(..., store)`); a conversation without the document
    pins `{}`. The clock reading and the seed stay outside the commit.
19. **The texts reach the guest unchanged** through
    `start_script(store_texts=...)`; `store=` keeps taking JSON values for
    the ordinary tool. `StoreWrites.texts` holds the normalized text of
    each set key beside its value.
20. **The surrogate check is a strict UTF-8 encode** of the key and of the
    value's JSON text (a deletion's key included), so the prelude imports
    nothing new and the probes' module list stays as it was. It calls
    `str.encode` itself, so a `str` subclass with its own `encode` cannot
    let a surrogate through (review round 1).
21. **The checkpoint count.** `checkpoint_when` is
    `info.deltas_since_base >= 64`: the first write is the base, the next
    64 are deltas and the 66th write is a new base; as-of reads and forks
    at an earlier entry return the same values after it (tested).
22. **Fixtures.** Both codemode fixtures were rewritten (the prelude hash
    in every fingerprint; the identity-ordered set probe of
    `codemode-journal-v1` moves with the prelude's allocations; the
    replay fixture's start stores are texts) and every manifest pinning a
    changed file was rehashed. The declared difference `result-and-store`
    is narrowed to what DE37b–c still own (owner `DE37c`); the
    receipt-time writes and the text form are DE37d's declared
    differences to add (table above).
23. **The abort case** uses `TaskScheduler.aabort_conversation` from a
    thread while the codemode port holds its stored result: the public
    task abort refuses a generation root, and the conversation abort is
    the path a host takes.

Host-Python matrix (DE35 decision 33, rerun after the last prelude
change, review round 1): the DE35a, DE35b and DE35c test files and
`test_durable_codemode_store.py` pass under CPython 3.11.15, 3.12.15,
3.13.12, 3.14.10 and 3.15.2 (`uv run --python 3.1x`, each in its own
environment, wasmtime 49.0.0), 2026-12-10: 112 passed and the Pi-source
check skipped under 3.13–3.15; under 3.11 and 3.12 111 passed and also
the `os.waitid` case skipped (it needs Python 3.13 on macOS). Under 3.11
the package did not import on main (DE39d's `_Execution.names` had a
`MappingProxyType` default, which 3.11's dataclasses refuse as mutable);
a separate commit gives it a `default_factory`, and the matrix ran with
it. In the first matrix run (before review round 1) one 3.12 run had one
failure that three reruns did not reproduce.

DE37a review (Codex `gpt-6.2-sol`, high): round 1 ISSUES (a `str`
subclass could bypass the surrogate check; the receipt cases never
deleted a stored key), round 2 ISSUES (the upgrade case pinned the
seeded store instead of DE36's empty one), round 3 CLEAN.

## DE37b acceptance

`tests/durable/test_durable_codemode_tool.py` (extended), Memory and
SQLite:

- A schema-less error whose text fits `reply_bytes` alone but not
  together with its `structured_output` copy: the script gets the
  size-limit `ToolError` without the attribute, live and replayed. A
  script that submits a tool call and returns at once: the call has a
  `cancelled` row and no child. A script that submits a tool call and
  then times out with the call still queued: the row is there,
  `cancelled`.
- A submitted call that fails with a property: the first and a second
  `.result()` both raise with the same `structured_output`, and one
  without a property raises without the attribute, live and replayed.
- Pi's three result-mapping cases in Python (`error.structured_output`,
  a structured tool's error with and without a value, a schema-less tool
  with images resolving with its text), live and replayed after a SIGKILL
  (the replay hands the script the same values).
- Pi's details case: rows `echo` ok, `fails` error with its text, `hold`
  cancelled, `durationMs >= 0`; a locally refused call's row is `error`
  with the refusal text, live and on a replay; details on a refusal and a divergence; a
  rerun's details list the replayed calls.
- A version-1 start is refused on its rerun with the version text.
- A schema-less nested tool with lowered `OutputLimits` returning a
  longer text, and the same tool returning that text beside an image as
  an error: the script's value, and the error's `structured_output`,
  are the bounded text, live and replayed (decision 6). A multi-block
  error (`abcd`, an image, `wxyz`) under a limit that keeps the tail: the
  error's `structured_output` is the string `"wxyz"`, live and replayed.
  A plain-text schema-less result (no blocks), as success and as error:
  the script gets its text, live and replayed. A nested call interrupted
  by a restart, and one ended by the restart limit: the script's error
  message is the stored interruption or restart-limit reason the model
  would see, not `Tool <name> failed`, live and replayed; for a
  schema-less tool interrupted with retained progress text, the message
  is still that reason and the error's `structured_output` is `""` (Pi's
  dropped property). A nested child that faulted and one orphaned, for
  a schema-less tool and for a structured one: the schema-less error's
  `structured_output` is `""`, the structured one has none. A blocked
  call that an `afterTool` hook turns into a success: the schema-less
  script gets the hook's text, the structured one `None`. A structured
  tool that raises, with an `afterTool` hook adding a schema-valid value,
  next to a structured tool that returns an ordinary error with the same
  value, text and diagnostic: the first rejects (disposition
  `harness`), the second resolves with the value (disposition `error`),
  live and replayed. The same raising structured tool with an `afterTool`
  hook adding a schema-valid value: the script's call rejects with the
  failed ending's text and no `structured_output`, live and replayed. A
  schema-less tool that raises after retaining
  progress text: the message is the failed ending's text, not the
  progress text, live and replayed. A nested child that faulted, one
  orphaned and one held, and children ended through `_store_ended`
  (aborted, interrupted, abandoned): the script's message is the fault,
  orphan, hold or ending reason, with disposition `harness`. A
  structured tool whose port raises `ToolArgumentError`, with an
  `afterTool` hook adding a schema-valid value and rewriting the text:
  the script's call rejects with the original argument error's text,
  live and replayed. The same port-raised argument error turned into a
  success by `afterTool` with a schema-valid value resolves with that
  value, while a `beforeTool` block turned into a success resolves with
  `None`, live and replayed.
- The fixtures `codemode-journal-v1` and `codemode-replay-v1` rewritten
  (DE35 decision 31) with the new fingerprint, manifests rehashed; the
  DE35a, DE35b, DE35c and DE36 test files pass under CPython 3.11–3.15,
  recorded as DE35c recorded them.

## DE37b decisions (2026-12-10)

Implementation choices, recorded without an owner question:

34. **A Harness rejection is told by a stored `rejection`.** `_reject`
    records `{"code", "message"}` (the coded diagnostic's) in a nested
    call's output while the result stays an error (the `afterTool`
    build's `erred` flag), as `_Tool.run` does for a port-raised
    `ToolArgumentError` (`invalid_arguments`, the executor's text
    shortened as a diagnostic's); `_structured` keeps it while the final
    result is an error. Model-issued calls record nothing, so their
    receipts are unchanged. Reason: one field and one rule for both paths;
    a tool can report the Harness's codes, but not this field.
35. **Results stored before DE37b** have neither field and map as
    ordinary errors (a DE24e2d rejection's empty text gives the
    diagnostic's message, one stored before DE24e2d its text). Reason:
    only a codemode call started under version 1 could read one on a
    rerun, and the version refuses it.
36. **`ended` holds the reason whole**, also when `harness_diagnostic` had
    no room left for it. `rejection` and `ended` are optional fields of a
    version-2 stored output, checked by `read_native_tool_output` (the
    codes of each field, never both); the projection does not read them.
37. **`NestedToolResult`** gains `disposition`, `error_messages` (the
    Harness's reason first, then every error diagnostic as stored, a
    Harness diagnostic of the same reason included: the port-raised
    argument refusal stores none, so dropping a matching one could drop
    the tool's own, review round 1) and `script_text` (`bound_text` of the stored text
    under the stored limits: a result with blocks stores their text
    joined, which is `textOf`). `None` defaults keep every other producer
    as it was (`is_error` decides).
38. **Rows.** A row starts in `_on_call` before any guard, and, when
    `_decide` stores any outcome, for each call the run accepted and never
    answered (`ScriptRun.unanswered()`, the run's own record), so an
    outcome decided before those calls were dispatched (a fingerprint
    refusal, an unexpected error) lists them too (review round 1); only
    tool calls have rows. `durationMs` is
    whole ms from the keyed call's start (its launch, or the replay's
    read), and a cancelled row's runs until the outcome is decided. A
    returned error's `error` is the mapping's message, also when the
    script got a value; a local refusal's is its text. `_decide` adds
    `details` after its quiesce, so every stored outcome has it. The
    codemode tool's result carries it as its `details` (Pi's result
    details); an outcome stored before DE37b has none. The rows grow with
    the calls a script makes, as Pi's and as the journal do.
39. **The wire.** Only a tool call's error carries `properties`, encoded
    like a value (no NaN, string keys); the guest refuses a non-object
    `properties` as a protocol failure.
40. **Tests.** A new `tests/durable/test_durable_codemode_mapping.py`
    instead of extending `test_durable_codemode_tool.py` (in the journal
    fixture's closure): the script-level cases run in one script, live
    on Memory and SQLite and once more replayed after a SIGKILL that cuts
    the call before its outcome's commit (every call answered from its
    stored output, none launched). Children that end interrupted, abandoned
    (`_store_ended`'s `ended`) or blocked are pinned where they are made,
    in `test_tool_nested.py`; faulted, orphaned, held, failed, restart-
    limit and aborted results on `returned()`, `fallback_result()` and
    `held_result()` over outputs `native_tool_output` builds. Live and
    replayed calls map through the same `returned()` of the same stored
    output, so one live case per stored shape and one replay of the
    script-level cases pin both.
41. **Fixtures.** Both rewritten (version 2, the prelude hash, `details`),
    with `durationMs` masked as real time, and the replay fixture's
    fingerprint divergence checks the fingerprint once its run accepted
    its first call, so its rows are the same on every run (review round
    2); `error-properties` retired for
    `error-property-spelling` and `call-rows`, `module-version` and
    `result-and-store` updated; every manifest pinning a changed file
    rehashed.
42. **On DE37c.** DE37b and DE37c ran in parallel; DE37b was rebased onto
    DE37c, and its decisions are numbered 34–42, after DE37c's 24–33. As Pi's
    `complete`, `_complete` waits as `_decide` does, then takes the rows
    (with the run's unanswered calls, decision 38) once: they are the
    failure's call summary of `format_result` (replacing
    `ScriptOutcome.calls`, DE37c decision 29) and the stored `details`,
    with `fullOutputPath` beside `calls` when the output was cut;
    `_decide` adds rows only to an outcome without `details`. Reason: one
    source for both lists, so the summary and `details.calls` never
    disagree, and Pi's `{...details, fullOutputPath}`. The manifests'
    `result-and-store` keeps DE37c's narrowed text with `details.calls`
    added (owner DE37d), and DE37b's `error-property-spelling` and
    `call-rows` stand beside it, the same in both codemode manifests.
43. **A local argument refusal is a Harness error.** A call refused by its
    arguments alone (not strict durable JSON, before any admission; Pi has
    no such refusal) rejects as decision 7's Harness errors do: a
    schema-less tool's `ToolError` has `structured_output` `""`, a
    structured tool's none, live and on a replay from its journal entry
    (review round 1 of the rebase).

Host-Python matrix (DE35 decision 33, on the slice's last tree; the
prelude changed in its first commit only): the DE35a
(`tests/test_native_codemode_deterministic.py`), DE35b, DE35c and DE36
test files (`test_durable_codemode_tool.py`, `_replay`, `_release`,
`_divergence`, `_closing`, both codemode fixture tests and the replay
stress test), `test_durable_codemode_store.py` and
`test_durable_codemode_mapping.py` pass under CPython 3.11.15, 3.12.15,
3.13.12, 3.14.10 and 3.15.2 (`uv run --python 3.1x`, each in its own
environment, wasmtime 49.0.0), 2026-12-10: 524 passed and the two
Pi-source checks skipped under 3.13–3.15; under 3.11 and 3.12 523 passed
and also the `os.waitid` case skipped (it needs Python 3.13 on macOS).

DE37b review (Codex `gpt-6.2-sol`, high): round 1 ISSUES (calls the run
accepted but never answered were missing from an early refusal's rows; a
tool diagnostic matching the Harness reason was dropped; the reply-limit
case was not replayed), round 2 ISSUES (the replay fixture's fingerprint
divergence rows depended on timing), round 3 CLEAN.

DE37b on DE37c (the rebase, decisions 42–43; the host-Python matrix above
ran before it, and the rebase does not change the prelude) review (Codex
`gpt-6.2-sol`, high, cumulative over the rebased slice): round 1 ISSUES (a
call refused by its arguments alone had no `structured_output`, decision
43), round 2 ISSUES (the release note did not say so), round 3 CLEAN.

## DE37c acceptance

`tests/durable/test_durable_codemode_output.py`, Memory and SQLite, with a
local environment in a temp directory:

- Pi's output cases of the table above in Python, with the header, the
  item markers, the console block, the cut text with its warning and
  full-output line, the line budget, the image labels and blocks; Pi's
  "inside the tool's output limits" case against the native bound
  (decision 9): a 1 MB ASCII output, a 1 MB CJK output (3 bytes per
  unit), an astral-character output and a 10 000-line output, each also
  with 20 shown images (16 shown, 4 in the "more images" line), and a
  `max_output_tokens` of 100 with images (200 units at each end), with a
  working writer: each result is within 51 200 bytes, 2000 lines and
  65 536 characters, cut once by `format_result` (the native truncation
  reports no cut) with decision 9's budgets at each end (6 400 units or
  950 lines when no fixed part is large), and `output.txt` holds the
  whole body. An astral character straddling the head's end and another
  the tail's start are both cut inward (the result valid UTF-8).
- **Failing writes.** An image-only output of 1000 images whose writes
  all fail (long error texts with line breaks), and the same with half
  the writes failing: the result is within the same bounds, there is no
  cut and no `output.txt`, each shown label is one line with the cut
  error, and the "more images" line counts 0 saved and 984 failed, then
  the saved and failed halves.
- **Fixtures.** Both codemode fixtures rewritten and rehashed (decision
  15).
- **Stable paths.** Pi's crash case: the environment's `write_file` blocks
  after writing `output.txt` and the host is SIGKILLed; the rerun's
  `fullOutputPath` is the first path and the directory holds only
  `output.txt`. A second case cuts after `outputDir`'s commit before any
  file: the rerun writes into the recorded directory.
- **Errors.** No environment, and a `write_file` that fails, give the
  labels of decision 10 and keep the result. An environment whose
  `create_temp_dir` returns an unusable path, with a cut output and five
  images: `create_temp_dir` is called once and every write fails with
  the unusable-path text; the same for a path with a lone surrogate. A
  `write_file` failing with an error holding a lone surrogate and line
  breaks: the label is one valid UTF-8 line and the result is kept.
- **`read` and `image()`.** The durable `read` tool's image result shown
  with `image()` is saved and labelled (U53's code mode cell).
- **Expiry.** A deadline passed during the interruption: stored refusal
  (its `details` come with DE37b, decision 29), no worker, no new
  admission, no `outputDir`.

## DE37c decisions (2026-12-10)

Implementation choices, recorded without an owner question (DE37c ran in
parallel with DE37b, so it touches neither the result mapping nor
`details.calls`):

24. **Images are written before the text is cut.** Their labels are fixed
    parts the budgets count (decision 9), so `format_result` writes every
    distinct image first, then decides the cut and writes `output.txt`.
    Pi writes `output.txt` first; names, numbering (first appearance in
    output order) and contents are Pi's, and a rerun overwrites the same
    paths whatever the order. DE37d's comparison compares the writes by
    name.
25. **`F` and `L` are upper bounds.** Each fixed part counts its UTF-8
    bytes and its lines plus two separators; the cut's warning is counted
    with an empty head and tail and the largest removed-token count. The
    no-cut check is Pi's (`units <= budget`, `lines <= 2 * lineBudget`)
    with the budgets of the fixed parts without a cut. With decision 9's
    caps (16 labels, errors of 200 units, paths of 512 bytes) the bounds
    stay below 12 800 bytes and 100 lines, so the budgets are 6 400 units
    and 950 lines at each end; the formula only guards the bound.
26. **The "more images" line** stands where the 17th image stood (the
    others past the 16th are dropped) and counts the image occurrences past
    the 16th by their file's write, so an image shown again counts with
    its one write. It says `saved to <dir>` only when one was saved, else
    `0 saved`: without a saved file there is no directory to name.
27. **No value item.** A Python script is executed, not evaluated, so
    there is no returned value (Pi's `valueText`); the layout's other
    items are Pi's. Console output stays a stream (a `print()` ends its own
    line) and is joined as the coding agent's layout joins it
    (`codemode/result.py`'s helpers, unchanged); Pi joins `console` lines
    with newlines, which is the same text for `print()` lines.
28. **Wall time** is `now - startedAt` of the call's clock (so the
    fixtures' counter clock makes it deterministic) and is formatted as
    JavaScript's `toFixed(1)`: the exact binary value rounded half up
    (1150 ms is `1.1`, 1250 ms `1.3`).
29. **Until DE37b and DE38b.** The failure's call summary lists the run's
    own call records (`ScriptOutcome.calls`, name and status) until DE37b's
    `details.calls` rows replace them; `generated_images` is 0 until DE38b
    counts `models.generateImages()` images. `details` is stored only with
    `fullOutputPath`; DE37b stores it on every outcome, refusals and
    divergence included.
30. **The stored shape is Pi's blocks.** `result.output` is the header
    block, then text and image blocks (`{"type": "image", "data",
    "mimeType"}`); `codemode_docs.result_blocks` turns a stored result with
    an image into native `TextContent`/`ImageContent` blocks, a text-only
    one stays text. The model's text is the text blocks joined by newlines,
    so an empty line follows "Output:". A result stored before DE37c (one
    text block) is returned as stored.
31. **The writer** (`codemode_output.output_files`) runs with
    `format_result` on a thread of its own, since the environment and the
    call's commits block; the environment is the call's
    (`DurableToolContext.env`), the cancel event the call's. An exception
    of a commit or of the environment becomes the write's error text. A
    directory path is unusable when it is not a string, is over 512 UTF-8
    bytes, does not encode as strict UTF-8, or holds a C0 or C1 control
    character, DEL, U+2028 or U+2029; a fixed part's error text has the
    same characters turned into spaces.
32. **Fixtures.** Both codemode fixtures were rewritten (the stored
    outcome's blocks). `durable/codemode_output.py` joined both closures
    and every manifest whose closure holds the codemode modules, all
    rehashed. `result-and-store` is narrowed to what is left (no
    `details.calls`; the store's text form and receipt-time writes), owner
    DE37d, which turns it into its declared differences; the manifests'
    owner pattern admits DE37d.
33. **Lone surrogates in the body** (a script's text or console output,
    an error message) are replaced by U+FFFD before the budgets and the
    spill, so the preview and `output.txt` hold the same valid UTF-8 text
    and the native result check never refuses it (review round 1). A line
    budget of 0 keeps no tail line (Python's `[-0:]` would keep them all;
    only limits below the native bound reach it).

DE37c tests: `tests/durable/test_durable_codemode_output.py`, 45 cases
(23 of `format_result` with a recording writer, 22 of the tool on Memory
and SQLite with a local environment and two SIGKILL cuts).

DE37c review (Codex `gpt-6.2-sol`, high): round 1 ISSUES (lone surrogates
in the body could make the native result check refuse a stored result; a
zero line budget kept every tail line; the expiry criterion still asked
for DE37b's `details`), round 2 CLEAN.

## DE37d acceptance

- `scripts/durable_reference/` capture of `codemode-output-v1` (Pi's
  `formatResult` at the pin, Node from a verified archive, as DE34e and
  DE33g) and `tests/durable/test_codemode_output_comparison.py`: every
  input equal, under the declared projections. The limits are an input,
  so the capture runs Pi's `formatResult` both with Pi's limits and with
  the native bound of decision 9, and the native comparison uses the
  latter. Declared projection `error-label`: Pi interpolates a writer's
  error verbatim, native makes it one line and cuts it (decision 9); the
  comparison applies that normalization to Pi's labels and full-output
  line, and the inputs include a failed write with a long multi-line
  error.
- The native fixtures cover a store write, details, an image and a cut
  output; their declared differences gain decision 8's and decision 9's
  unit counting, the separate ordinary store (decision 2), and keyword
  argument globals unchanged.
- Docs: the durable store (scope, fork, atomic commit, limits) in
  [Python codemode](../codemode.md), [durable forks](../durable-forks.md)
  and [document history](../durable-document-history.md); details,
  output files and their lifetime in [durable tools](../durable-tools.md).
- P38: branch evidence with DE34's discovery half; closes with the
  delivered revision's gates.

## DE37d decisions (2026-12-10)

Implementation choices, recorded without an owner question:

44. **The cases are a script, the capture one file.**
    `scripts/durable_reference/codemode_output_cases.py` prints 31 cases
    (`CodemodeResult`, `generatedImages`, `wallMs`, `maxOutputTokens`,
    `calls` and the writer: a directory, failing names or no environment);
    `codemode_output_capture.mts` runs Pi's `formatResult` over them once
    with Pi's limits and once with the native bound and records each write
    as name, kind, SHA-256 and length; the capture keeps the hash of the
    cases it read, which the native test recomputes. Reason: large inputs
    (cuts of 33 000 units) stay out of the repository, and the writes are
    compared by content without committing `output.txt`. The comparison
    test writes decision 9's one-line error out itself rather than calling
    the formatter's `one_line`, so a changed cut of the labels fails it
    (review round 1).
45. **Pi's own limits as digests.** The run with Pi's limits keeps each
    content block as its SHA-256 and length: it only shows where the limits
    differ, and the native test checks that Pi's two runs differ exactly in
    the seven cases the native bound cuts and Pi's does not
    (`cut-small-budget`, cut by its token budget, is the same under both).
    Reason: a 170 KB fixture instead of 400 KB, nothing compared less.
46. **Inputs mapped, outputs projected.** Native gets each case as a
    Python script produces it (decision 27 of DE37c): a `console` line is
    a `print()` write (the line and its newline), a value is a last
    `text()` item of its compact JSON, a `script` error's message is its
    stack, else `<name>: <message>`. Pi's capture is projected only by the
    three declared projections (`error-label`, `cut-boundary`,
    `images-shown`), each for the cases that declare it and required to
    change them. Reason: a mapping of the inputs is exact for these cases
    and leaves the layout itself compared byte for byte.
47. **The phase accepts Pi's half pair, there only.** The shared strict
    JSON check refuses lone surrogates; the phase script checks a copy with
    them as U+FFFD in the text blocks of `cut-astral-boundary`'s
    native-bound content alone (Pi's cut keeps half a pair there, which JSON
    carries as an escape), so a lone surrogate anywhere else, an image
    block's included, is invalid evidence (exit 2). The shared check is
    unchanged (review rounds 1 and 2). **The reference is refused unless
    it is well formed, then attested twice** (review rounds 1–4; round 4
    did not converge, so the design became one strict validator up front
    instead of more guards): first everything the checks read is validated
    (a receipt object with the integer schema version 2, both inventories
    at its digests, each a non-empty object of relative paths naming
    regular files inside the snapshot, links resolved, and lowercase
    SHA-256 digests); then the parent phases' attestation
    (`attest_reference` of `durable_reference_acceptance.py`: a fresh,
    complete run with every required case equal, its archive, adapters
    and installed dependencies), every listed file of both inventories at
    its digest, and the parent manifest's pinned sources and the phase's
    own listed. Any malformed evidence exits 2, never 1; the snapshot must
    be a real directory and the receipt and inventories regular files
    (review round 5). Documented limits (review round 5, after which only
    findings that can occur in real operation are fixed):
    - The case auxiliary artifact names a receipt lists are trusted as the
      shared `attest_reference` trusts them for every parent phase: the
      reference directory is the operator's own output of the pinned
      runner, and that shared code is not this slice's to change.
    - A reference directory changed by hand while the phase runs, or built
      to attack the checker (beyond the shapes refused above), is out of
      scope for the same reason.
48. **The native fixture.** `codemode-journal-v1` gains the scenario
    `store-image-cut` (`store()` of a value and a deletion, a tool call,
    an image, 200 lines under a budget of 50 tokens) and every
    first-attempt trace records `store` (the conversation's
    `pi.codemode.store` values after the receipt) and `outputFiles` (paths
    relative to the output directory, and sizes), with a local environment;
    the test checks that the call created at most one directory, nothing
    else, and masks exactly that one as `<outputDir>` in every string value
    (review rounds 1 and 2). The
    SIGKILL cuts keep their traces (their script stores nothing and writes
    no file). The
    replay fixture's traces are unchanged; its manifest was rehashed
    (its closure holds the journal fixture's test).
49. **`result-and-store` becomes five declared differences**, the same in
    both codemode manifests: `store-text-form`, `store-at-receipt` and
    `ordinary-store` (DE37a), `output-bound` and `output-layout` (DE37c).
    `output-layout` cites `output.ts`, which joins the journal manifest's
    sources. Keyword-argument globals (`globals-keyword-arguments`) and
    the row counting (`call-rows`) stay as they were.
50. **P38's evidence cell** names DE34's discovery half and DE37a–d; the
    status stays `OPEN` in the coverage index until the DE45 audit (no
    pinned row changes).

DE37d tests: `tests/durable/test_codemode_output_comparison.py` (31 cases
and five checks), `tests/durable/test_codemode_output_phase.py` (the phase
script without a reference), `tests/durable/test_codemode_journal_fixture.py`
(the new scenario on Memory and SQLite). Without the projections the
declaring cases fail (four); without the fixture rewrite every trace fails.
The phase ran over a verified reference (Node 26.13.0 from the official
`node-v26.13.0-darwin-arm64.tar.xz`, SHA256
`6f5b3187d9df9fc007e881167905bc7d69ad26450ddc377c83d63256a2495b6e`, checked
against the release's `SHASUMS256.txt`, unpacked in the worker's folder):
`scripts/durable_codemode_output_comparison.py` exited 0.

DE37d review (Codex `gpt-6.2-sol`, high; round 1 cumulative over the
slice): round 1 ISSUES (the reference receipt checks were too weak; the
half-pair exception covered every string; the label error was pinned
through the formatter's own `one_line`; the fixture masked output
directories loosely; the cut traces lack the new fields; 31 cases, not
30), round 2 ISSUES (receipt cases not checked; an image block's text was
masked; the path masking ran over serialized JSON), round 3 ISSUES (the
dependency inventory and the parent pins were no longer checked; a
malformed receipt exited 1), round 4 ISSUES, not converging (inventory
shapes, a float schema version, paths outside the snapshot): the
reference check became one strict validator up front, round 5 ISSUES, not
converging (a linked snapshot, a pipe as receipt, runtime errors exiting 1
fixed; the shared attestation's auxiliary names recorded as a limit,
decision 47), round 6 CLEAN.

## Expected declared differences to Pi

| Difference | Pi | Pipy | Owner |
| --- | --- | --- | --- |
| Error property spelling | `error.structuredOutput` | `ToolError.structured_output` | DE37b |
| Character counting in cuts | UTF-16 units | Budget in UTF-16 units (decision 9); row previews in code points (decision 8) | DE37b, DE37c |
| `durationMs` source | The nested result's | Measured by the attempt around the keyed call | DE37b |
| Ordinary store | Pi has one store | The ordinary loop keeps `codemode-store` custom entries; the durable tool uses `pi.codemode.store` | DE37a |
| Script language | JavaScript scripts in the script-level cases | Python scripts; the layout itself is compared with Pi's | DE35c, DE37d |
| Output limits | 4 MiB, 100 000 lines; default budget 40 000 units | The native bound (50 KiB, 2000 lines): 12 800 units (6 400 at each end) and 950 lines at each end | DE37c (coordinator decision 2026-12-09) |
| Images shown | Every image with its label | At most 16 shown; the rest saved and counted in one line (decision 11) | DE37c |
| When the writes land | With the script's result (`complete`) | With the call's receipt, after `afterTool` (decision 3) | DE37a |
| Store values | JSON values in `pi.codemode.store`; any JavaScript string | Each value's JSON text as the guest sent it; `store()` refuses keys and values with surrogate code points (decision 4) | DE37a |
| Writer error labels | Error text verbatim | One line, lone surrogates repaired, cut to 200 units (decision 9; DE37d projection `error-label`) | DE37c |
| Cut boundary | `truncate` may keep half a surrogate pair | The cut moves inward to a whole character (decision 9) | DE37c |
| Returned value and console | A value item from the script's return value; `console` lines joined with newlines | A Python script returns no value; `print()` output is a stream joined as written (DE37c decision 27; the comparison maps Pi's inputs, DE37d decision 46) | DE37c |
| Write order | `output.txt`, then the images | The images, then `output.txt`; same names and contents (DE37c decision 24) | DE37c |
| Rejection reason | The harness diagnostic | The same coded diagnostic, stored since DE24e2d; native renders its code in `<harness>` (decision 6, DE24e2d note) | DE24e2d, DE37b |
| Legacy import of the ordinary store | One store | `codemode-store` custom entries of an ordinary session are not imported into `pi.codemode.store`; a session moved to the durable host starts with an empty store | DE37a (coordinator decision 2026-12-09) |

## Recorded decisions

Coordinator decisions of 2026-12-09, recorded without an owner question:

1. **The ordinary store is not imported.** Legacy import does not carry
   `codemode-store` custom entries of an ordinary session into
   `pi.codemode.store`; a session moved to the durable host starts with an
   empty durable store. A declared difference of legacy import (table
   above), owned by DE37a; DE37d's docs say so.
2. **Output directories are never deleted**, as in Pi; a temp
   directory's cleanup belongs to the environment's lifetime, not to
   codemode (decision 10).
3. **The native output bound stays for codemode.** Pi's codemode result
   may be up to 4 MiB; native tool output is capped at 50 KiB and 2000
   lines for every tool (DE33), and raising it for one tool would touch
   the stored progress and receipt limits of all tools. When a result is
   cut and its spill succeeds, the whole body is in `output.txt`, which
   the model reads with `read`; without an environment, or when the
   write fails, the result says so in its full-output line and the cut
   text is all there is (decisions 9, 10). The recovery docs point to
   `output.txt` only for a result whose full-output line names it.

## Open questions for the owner

None.
