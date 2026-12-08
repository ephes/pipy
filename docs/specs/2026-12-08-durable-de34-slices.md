# DE34 — tool search and codemode discovery

Target: Pi durable `v1.5.0` (`f9a26365568127461c47a07a37dcb42c140a3ac5`),
package `packages/durable`: code `src/search.ts` (`rankDocuments`,
`tokenize`), `src/tool-search/tool-search.ts` (`createToolSearchTool`,
`createToolSearchExtension`), `src/codemode/describe.ts`
(`CodemodeNamespace`, `namespaceOf`, `declarationOf`, `sampleOf`,
`codemodeSection`) and the discovery part of `src/codemode/codemode.ts`
(the `tools` and `namespaces` of the run's `Start`, `discover()`, the
hidden `pi.codemode.` prefix of `models.ts`). Tests: `search.test.ts`,
`tool-search.test.ts`, the section cases of `codemode-describe.test.ts`
and the discovery cases of `codemode.test.ts`.
Plan row
[DE34 / DE33](2026-10-19-durable-execution-plan.md#milestone-c-full-workflows-python-codemode-and-host-facilities),
parity row P35 (deferred discovery) and the discovery half of P38
(codemode globals), and bridge row U54 (ranking with a separate name
field, Unicode tokenization). DE34e's pinned comparison passes for P35
and U54; they close with the delivered revision's gates (see the DE34e
acceptance); P38 stays OPEN until DE37. Docs:
[durable tools](../durable-tools.md) and
[durable agent](../durable-agent.md).

Paths below are relative to `src/pipy_harness/native/durable/`.

## What Pi's durable discovery is

1. **One ranker, two callers.** `rankDocuments(query, documents, limit)`
   is Okapi BM25 (k1 1.2, b 0.75) over a document's `text`, with the tool
   name and the namespace text as separate, unnormalized fields (a name
   term weighs 3 IDFs, a namespace term 0.5). It sorts by an exact name
   query first (`thread_read` names `mcp__app__thread_read`), then by how
   many query terms a document covers, then by score; a document whose
   whole local name (after the last `__`) is in the query gets a bonus of
   every query term's IDF. `tokenize` normalizes NFC, splits camelCase,
   keeps letters, marks and numbers of any script, segments words with
   `Intl.Segmenter` (so Chinese, Japanese and Thai without spaces split
   into dictionary words), drops English stop words and folds English
   plurals. The `tool_search` tool and code mode's `searchTools()` both
   use it (U54).
2. **`tool_search` loads deferred tools.** A model-only (`callers:
   ["model"]`), replay-safe tool searches the agent's `deferred` tools
   (model-callable, not yet offered), answers with a fixed text and
   `details: {loaded}`, and returns `control: {addTools: loaded}`, which
   appends the names to the conversation's `modelTools` (`add`), so the
   next request appends their declarations (no tool removed and declared
   again: the cached prefix holds). The extension (`tool-search`) is
   installed nowhere automatically.
3. **Code mode discovers from its start.** When a script starts, the
   codemode tool records the conversation's callable tools (deferred ones
   included, the internal `pi.codemode.*` tools marked hidden) with their
   samples, and the namespaces they belong to (a namespace is a name
   prefix; the longest wins), in the run's `Start`. `searchTools()`,
   `describeTool()` and `describeNamespace()` answer from that record, so
   a rerun after a restart answers the same even when the registry has
   changed. The `codemode` prompt section lists the callable tools by
   namespace within a token budget (3000, four characters a token).

## What main already has

- **Deferred tools and activation (DE21b, DE24, DE25b2).** Registry tools
  carry `callers` and `deferred` (`registry.Routing`); `resolve_agent`
  gives `tools`, `callable` and `deferred` (model-callable, not offered,
  by identity); `modelTools` `{remove, add}` loads deferred tools in load
  order (`agent.add_tool_names`); a tool result's `add_tools` control is
  applied in call order at the round's settlement (`round_settlement`);
  the generation appends the declarations of newly offered tools and
  hides withdrawn ones (`generation_agent.project_history`). Caller
  filtering of nested calls is DE24's (`tool_resolution`).
- **Exposure mapping (DE24e2a).** `tool_adapters` maps MCP and extension
  exposures to `callers`/`deferred`; MCP `codemode` exposure is read as
  `deferred` because the durable host has no code mode.
- **Ordinary loop discovery.** `native/tool_search.py` (the coding agent's
  ranker at pi-mono `a447ba11`: one text field with the name in it, ASCII
  terms only, score order) and `native/coding/codemode_discovery.py` (the
  ordinary codemode's `search_tools`/`describe_tool`/`describe_namespace`
  over `ToolNamespace` declarations and `tool_table` keys).
- Not on main: Pi 1.5's ranking and tokenizer, a durable `tool_search`
  tool or `tool-search` extension, durable codemode discovery values, the
  `codemode` section, a durable codemode tool (DE35–DE38).

## Slices

| Slice | Scope | Depends on | Status |
| --- | --- | --- | --- |
| DE34a | Pi 1.5 ranking and tokenizer without Storage: `search.py` with `SearchDocument(name, text, namespace_text)`, `rank_documents`, `tokenize` (NFC, camelCase, any script's letters/marks/numbers, the segmentation of decision 3, stop words, plural folding) and the exact-name normalization; Pi `search.test.ts` ported; a captured fixture of Pi's `rankDocuments` and `tokenize` over Pi's cases, U54 cases and seeded random document sets. | main | Implemented |
| DE34b | The durable `tool_search` tool and `tool-search` extension on DE34a: Pi `tool-search.ts` (schema, fixed description, `callers=("model",)`, `replay="safe"`, the search text of a registration, the empty-query and limit errors, the loaded text, `details.loaded`, `add_tools`); Pi `tool-search.test.ts`'s six cases on Memory and SQLite; SQLite reopen offers the loaded tools; SIGKILL after the search result's commit (no second search, loaded once) and after the intent before the result (the replay-safe rerun loads the same tools once). | DE34a | Implemented |
| DE34c | Durable codemode discovery values: Pi `describe.ts` (`CodemodeNamespace` by prefix, `namespace_of`, `declaration_of`/`sample_of`, `codemode_section` with `DEFAULT_CODEMODE_INLINE_BUDGET`), the start record (`tools` with `jsName`, sample, `structured`, `hidden`; `namespaces`) built from `agent.callable`, and `discover()` answering `searchTools`/`describeTool`/`describeNamespace` from the record with DE34a's ranker. A fixture tool stores the record in its task document in its first commit: SIGKILL after that commit, the registry then changes (tool removed, added, redeclared; namespace changed), and the rerun answers from the record (Memory and SQLite). Hidden tools never reach `ALL_TOOLS`, search or describe. | DE34a | Implemented |
| DE34d | Host exposure: the durable host installs the `tool-search` extension when it loads deferred MCP or extension tools (decision 7), MCP `codemode` stays as DE24e2a left it until DE35's tool exists (decision 25); headless and RPC tests where a model loads an MCP tool through `tool_search` and calls it, also after a reopen. | DE34b | Implemented |
| DE34e | The pinned comparison: reference phase `tool-search-v1` (Pi's ranking cases and the `tool-search.test.ts` scenarios on Pi and native over the faux provider), declared differences for decision 3, docs; closes P35 and U54 (P38 waits for DE37). | DE34b, DE34c | Implemented |

Order: a first; b and c can run in parallel after it; d follows b; e
closes DE34. Each slice is sized for about one worker run. DE34c's
section and discovery values are inputs of DE35's codemode tool, which
puts the record into its run document; DE34c does not add a codemode tool.

### Items earlier slices deferred to DE34

| Deferred item | From | Slice |
| --- | --- | --- |
| Ranking with a separate name field, coverage first, whole-name bonus, exact name (U54) | [release 1.5 bridge](2026-11-03-durable-release-1.5-bridge.md) | DE34a |
| Unicode tokenization (U54) | release 1.5 bridge | DE34a (decision 3), DE34e (declared difference) |
| Deferred tools the durable model cannot load (no `tool_search` in the durable host) | DE24e2a ([durable tools](../durable-tools.md)) | DE34b (tool), DE34d (host) |
| MCP `codemode` exposure read as `deferred` | DE24e2a | Stays until DE35 (a code mode tool); DE34d records it (decision 25) |
| Discovery stable across registry drift (P35 "stable discovery schema snapshot") | P35 | DE34c (record), DE35 (run document) |
| Hidden internal tools never leak to search | plan row | DE34c (DE38 adds the internal tools) |

### Overlaps

| Area | Other milestone | Who takes what |
| --- | --- | --- |
| Agent, `modelTools`, `add_tools` | DE21, DE25 (done) | DE34 reads `resolve_agent` and returns `add_tools`; it changes neither `agent.py` nor `round_settlement.py`. |
| Code Mode | DE35–DE38 | DE34c gives pure values and answers; the codemode tool, its run document, journal, store, models and internal tools stay with DE35–DE38. |
| Ordinary loop | native `tool_search.py`, `coding/codemode_discovery.py` | Not changed (decision 1). |
| Local shell, RPC and SDK tool output | DE32b3, DE43f2 (in progress) | Not touched. DE34d changes only the host's extension installation, not RPC events or tool output. |
| Product, TUI | DE42, DE43 | No DE34 slice changes a product default other than decision 7. |

## Design decisions

Decided here without an owner question; a later slice that changes one
records why.

1. **Own durable modules; the ordinary loop keeps its search.** Pi
   durable keeps its own copy of the coding agent's ranking; pipy's
   durable package does too (`search.py`, later `tool_search.py` and
   `codemode_discovery.py` under `durable/`). The ordinary loop's
   `native/tool_search.py` and `native/coding/codemode_discovery.py` port
   the coding agent at `a447ba11` and are not changed by DE34; moving them
   to 1.5's ranking is outside the durable campaign. DE34c reuses
   `native/codemode/declarations.py` (`render_tool_sample`,
   `to_codemode_identifier`) only where a test pins that it gives Pi's
   value.
2. **Exact port of the ranking.** Same constants, field weights, IDF over
   all three fields, length normalization of the text only, the
   whole-name bonus summed in query-term order, the sort keys (exact name,
   coverage, score) with ties in document order (Python's sort is stable
   as ES2019's is), `limit <= 0`, no terms or no documents give `[]`.
   `normalizeName` follows JavaScript: lower-case, then every UTF-16 code
   unit outside `[a-z0-9_$]` becomes `_` (an astral character is two).
3. **Segmentation without a dictionary.** Python has no `Intl.Segmenter`
   and no ICU, and no dependency is added. After Pi's normalization
   (everything but letters, marks and numbers is a space; Unicode
   categories from `unicodedata`), the non-ASCII path follows UAX #29
   where it needs no dictionary: text splits at spaces, a number that is
   neither a digit nor a letter-like number (category `No`: `½`, `²`)
   and marks without a base are not words, letters, marks and numbers of
   spaced scripts stay one word, and a run of Katakana stays one word.
   Inside a chunk, runs of scripts written without spaces (Han, Hiragana,
   Katakana, Thai, Lao, Khmer, Myanmar, by code-point blocks) split from
   the rest, and Katakana runs split from the other unspaced scripts, so a
   Katakana word is the same term next to Han or Hiragana as on its own
   (DE34a review), and a prolonged-sound or iteration mark (`ー`, `ｰ`,
   `ヽ`, `ヾ`) after Hiragana or Han stays in that run (`すごーい` has no
   lone `ー` term, DE34b); a run of the other unspaced scripts becomes its
   overlapping character bigrams (a combining mark stays with its base; a
   one-character run is its own term), the usual dictionary-free CJK
   search technique. So `tokenize` differs from Pi's exactly for text with
   those scripts, which the fixture lists and DE34e declares. Bigrams
   change term counts and text lengths, so scores of documents with such
   text differ from Pi's, and orders can too: a one-character query term
   of such a script inside a longer run finds nothing, and a query of
   several such words counts its bigrams as terms. The acceptance
   therefore splits the captured rankings: every case whose query and
   documents use only spaced scripts must give Pi's names in Pi's order
   (the seeded random sets draw only spaced-script words); a case with
   unspaced-script text must give Pi's names in Pi's order or appear in
   the test's list of declared ranking differences with the native order
   pinned. Pi's own Unicode cases (one query word of such a script against
   one document containing it) are expected to agree; a declared ranking
   difference is a DE34e declaration as well.
4. **Pi's values, captured.** As DE33b: the case list is a Python script
   under `scripts/durable_reference/`, a Node script runs Pi's
   `search.ts` (it imports nothing) on a pinned checkout by hand, and the
   output is a fixture under `tests/fixtures/durable/` that records the
   commit, the Node, ICU and Unicode versions. DE34e turns the comparison
   into a reference phase with a manifest.
5. **`tool_search` as Pi's, on the registry.** The tool is a registry
   tool (`executable_tool`, implementation `pi.tool-search.tool_search`,
   revision a digest of its declaration, `replay="safe"`,
   `callers=("model",)`), its port reads `api.agent().deferred` at the
   call's snapshot and returns `add_tools`. Errors (`query must not be
   empty`, `limit must be a positive integer`) are Pi's thrown errors
   mapped the way DE33b's decision 14 leaves open for tools; DE34b
   decides the mapping with a test against Pi's stored result.
6. **The discovery record is a value.** DE34c's start record is a
   canonical-codec value with Pi's field names, built once and stored by
   its owner; `discover()` is a pure function of the record and the call,
   so a rerun after any registry change gives the same answers. Pi's
   `ALL_TOOLS` key is the identifier (`toCodemodeIdentifier`); the
   ordinary loop's collision keys (`tool_table`) are not used by the
   durable record.
7. **The host offers `tool_search` when it has deferred tools.** Pi
   installs the extension nowhere; the ordinary pipy product activates
   `tool_search` when deferred tools exist (`session_builtins`). The
   durable host already loads MCP and extension tools as `deferred`
   (DE24e2a), which no durable model can load today, so DE34d installs
   the extension exactly when the host registered at least one deferred
   tool. Without deferred tools nothing changes.
8. **No pin raised.** `scheduler.py` and `session_core.py` are not changed
   by any DE34 slice.

## DE34a acceptance

`tests/durable/test_durable_search.py`, pure functions (no Storage, so no
Memory, SQLite or SIGKILL cases: nothing is stored):

- **Pi's values, captured.** `scripts/durable_reference/search_cases.py`
  lists 40 `tokenize` inputs (Pi `search.test.ts`'s, then stop words,
  plurals, acronyms and camelCase with digits, ligatures, `ß`, final
  sigma, `İ`, astral letters, emoji, `No` numbers, Katakana, Hiragana,
  Hangul, Lao, Khmer, Myanmar, mixed scripts) and 118 rankings (Pi's
  cases, the whole orders behind Pi's `limit: 1` cases, limits 0 and
  -1, empty queries and document sets, exact names with dashes, case,
  `__` prefixes, `$` and astral names, ties, namespace-only matches and
  long namespace text, and 60 seeded random document sets over a
  colliding vocabulary). `scripts/durable_reference/search_capture.mts`
  runs Pi durable 1.5.0's `search.ts` under Node (v26.14.0, ICU 79.1,
  Unicode 18.0, recorded) over them; the output is
  `tests/fixtures/durable/tool-search-rank-v1.expected.json` (recaptured
  on the pinned Node 26.13.0, ICU 78.3, Unicode 17.0 in DE34e with the
  same values, decision 20).
  `rank_documents` gives every captured ranking exactly (the declared
  ranking differences of decision 3 are an empty list: Pi's Unicode cases
  agree, and a test checks the random sets hold no unspaced-script text);
  `tokenize` gives
  every captured term list except the nine inputs in scripts written
  without spaces, whose native bigram terms the test pins (decision 3).
- **Pi's test file, literally.** Every case of Pi `search.test.ts`
  (tokenize, Unicode segmentation, canonical equivalence, punctuation and
  emoji; relevance and limit, Unicode queries, unknown and stop-word
  queries, namespace text, exact name, name above mentions, whole name,
  coverage first) is a native test with the same values, except the
  exact token lists of the unspaced scripts.
- **Native rules.** A mark without a base and `No` numbers are not words;
  a Katakana word next to Han or Hiragana is found by itself;
  a one-character term inside an unspaced run finds nothing (the known
  limit); the ranker does not change its documents.

Without the change the file fails at import (no `durable.search`).
Defaults unchanged: nothing uses the module yet; the ordinary loop's
`tool_search` and codemode discovery keep their ranker.

### DE34a decisions (2026-12-08)

9. **Bigrams only where Pi uses a dictionary.** The capture shows ICU
   keeps a Katakana run whole (`カタカナ`, `ﾃｽﾄ`), Hangul and Lao/Khmer/
   Myanmar runs as written when its dictionary finds no split, splits a
   Hiragana-only run into characters and Han/Kana mixtures into
   dictionary words, and drops `½` and `²` (no word-like segment). Native
   keeps Katakana-only runs and every spaced script whole, drops `No`
   numbers, splits Katakana runs from neighbouring Han and Hiragana (so
   `ファイル` finds `ファイルを開く`, review round 1), and bigrams every other
   unspaced run; matching Hiragana-only
   characters or Lao/Khmer/Myanmar whole runs would need ICU's data, so
   they stay declared differences.
10. **Node 26.14, not the runner's 26.13.** As DE33b's capture, the
    capture runs by hand on the host's Node; `search.ts` uses only
    `Intl.Segmenter`, whose ICU and Unicode versions the fixture records.
    DE34e reruns it in the pinned runtime.

DE34a review (`claude-review-loop`, Opus 5.5, effort high): round 1 found that a Katakana word next to Han or Hiragana
was split into bigrams, so `ファイル` did not find `ファイルを開く`; fixed in
`f0430380` (decision 9, a test per neighbour). One suggestion stayed open:
a prolonged-sound or iteration mark after Hiragana or Han became a term of
its own (`すごーい` gave `ー`); DE34b keeps it in the run (decision 3, test
`test_a_prolonged_sound_or_iteration_mark_stays_in_a_hiragana_or_han_run`).

## DE34b acceptance

`tests/durable/test_durable_tool_search.py`, over Memory and SQLite:

- **Pi's tool.** `tool_search.py`: `TOOL_SEARCH_TOOL` with Pi's fixed
  description and open schema, `callers=("model",)`, `replay="safe"`,
  implementation `pi.tool-search.tool_search`, revision the SHA-256 of
  its model declaration; `search_text` is Pi's `searchText`; the
  `tool-search` extension is installed nowhere by default.
- **Pi `tool-search.test.ts`, its six cases.** A deferred tool is offered
  only after `tool_search` loads it, its declaration appended (no
  `tools_removed`), `modelTools == {add: [...]}`, a later search sees only
  the tools not loaded; loads append in load order; loads by name (unknown
  and non-deferred names change nothing, remove wins, a load lifts it); a
  loaded tool comes back with its extension and a load appends to an
  explicit `modelTools` array; loads stay per fork branch and in the
  baseline after a reset; an unrelated query loads nothing (`No matching
  tools found.`, `details.loaded == []`).
- **Errors and limits.** An empty query and a limit that is not a
  positive integer (`0`, `-2`, `1.5`) are error results with Pi's
  messages that load nothing; `2.0` is the limit 2; extra arguments are
  allowed (open schema).
- **Restart.** A reopened SQLite session offers the loaded tools; a
  SIGKILL right after the search result's commit (the tool task's terminal
  commit) resumes without a second search and loads the tool once; a
  SIGKILL after the intent, before the result, reruns the replay-safe
  search, which loads the same tool once. Both cuts block after the kill.

Without the change the file fails at import (no `durable.tool_search`);
without `api.agent()` 15 of its cases fail.

### DE34b decisions (2026-12-08)

11. **Pi's thrown errors as returned error results.** As DE33b's edit
    (decision 14): the port reports a `tool_error` diagnostic with Pi's
    message and returns an error result without output, so the stored
    content is `<harness>\n[error (tool_error)] query must not be
    empty\n</harness>`. Pi's Harness renders `[error] ...` and ends the
    tool task `failed` (`Tool tool_search threw`); native renders the
    diagnostic code and ends it `completed`. DE34e declares both
    differences; if DE33d adds a thrown-error mapping, `tool_search` moves
    to it.
12. **`api.agent()` is the phase agent.** Pi `ToolExecutionApi.agent` is
    the calling conversation's agent as the tool task's phase resolved it;
    native `DurableToolApi.agent()` returns the agent the phase's hooks
    resolved (`HookRunner.agent`), rejects after the call ended and
    without an agent source. A replay therefore searches the deferred
    tools of its own phase, which may differ from the first attempt's
    after a registry change; loading is by name, so a repeated load
    changes nothing.
13. **A foreign schema.** Pi's `limit` is `num()`, `type: "number"`,
    outside pipy's strict schema subset; the tool's definition uses
    `schema_mode="foreign"` (`tools/foreign_schema.py` validates), which
    keeps Pi's declaration byte for byte.
14. **Prolonged-sound and iteration marks.** `ー`, `ｰ`, `ヽ` and `ヾ` are
    Katakana-block characters that Japanese also writes after Hiragana
    and Han (`すごーい`); native keeps them in a preceding Hiragana/Han run (their
    bigrams). After Katakana, Thai, Lao, Khmer, Myanmar, a spaced script or
    on their own they stay Katakana as before (review round 1). Captured Pi cases are unchanged.

DE34b review (`claude-review-loop`, Opus 5.5, effort high, baseline
`f0430380`): round 1 SUGGESTIONS_ONLY, one suggestion: the mark rule of
decision 14 also joined `ー` to Thai, Lao, Khmer and Myanmar runs; it now
applies after Hiragana and Han only, pinned by a Thai and a Khmer case.
Round 2 CLEAN, no findings; the loop converged.

## DE34c acceptance

`tests/durable/test_durable_codemode_discovery.py`:

- **Pi's section cases.** `codemode-describe.test.ts`'s section cases
  (declarations grouped by namespace, the budget with every namespace
  before any is complete, the longest prefix, the section from the
  callable tools without deferred and internal tools), plus the unlisted
  tools without a namespace, `localeCompare` order and UTF-16 costs.
- **Pi's discovery cases.** `codemode.test.ts`'s "finds tools with
  searchTools(), describeTool(), and describeNamespace(), and lists them in
  ALL_TOOLS" and "finds it in ALL_TOOLS" for a deferred tool;
  `codemode-models.test.ts`'s hidden tools (no `ALL_TOOLS` entry, no
  search hit, no description); the record's fields, its canonical-codec
  round trip, Pi's errors, namespaces by name or identifier, limits.
- **The record across a cut.** A fixture task (decision 18) stores the
  record in its task document in its first commit. On SQLite a child
  process is SIGKILLed right after that commit (and, as the contrast, right
  before it); on Memory the store is taken as of the same points. The
  registry then changes (`echo` removed, `fresh` added, `list_issues`
  redeclared, the `github` namespace's description changed and a
  `tracker` namespace added), and the rerun answers every query from the
  stored record, which differs from the changed registry's in each answer;
  after a cut before the commit it records the changed registry.

Without the change the file fails at import (no
`durable.codemode_discovery`). Defaults unchanged: nothing uses the module
yet; the ordinary loop's code mode discovery keeps its own.

### DE34c decisions (2026-12-08)

15. **Python spelling, Pi's record.** Pipy's code mode runs Python (DE35
    builds on `native/codemode`), so a sample is
    `codemode/declarations.py`'s Python declaration
    (`tools.read(args: {...}) -> str`), the identifier is
    `to_codemode_identifier`'s (Pi's for every pipy tool name, which holds
    only letters, digits and `_`, except that a Python keyword gets a
    trailing `_`; a test pins both), the helpers are `search_tools`,
    `describe_tool` and `describe_namespace` with keyword arguments and
    snake_case error messages, and the section says
    `tools.<name>(args)` and `search_tools()`. The record keeps Pi's field
    names (`jsName`, `structured`, `hidden`). As Pi's `sampleOf`, a sample
    has the tool's description only; the ordinary loop's prompt guidelines
    are not appended. DE34e declares these differences.
16. **Internal prefix `pi_codemode__`.** A pipy tool name cannot hold
    Pi's `pi.codemode.`; DE38 names code mode's internal tools with
    `pi_codemode__`, which marks them hidden in the record.
17. **`localeCompare` without ICU.** Namespaces sort by ICU root order for
    ASCII (white space, punctuation and symbols in ICU's order, digits,
    letters without case, lower case before upper case at equal letters);
    other characters follow by code point. Section costs count UTF-16 code
    units, as JavaScript's `length`.
18. **A fixture task, not a tool.** Pipy's `DurableToolApi` has no
    `agent()` yet; DE34b's tool needs one and adds it. DE34c's fixture is
    a durable task that resolves the committed agent against the current
    registry (Pi's `api.agent()`) and stores the record in its task
    document in its first commit; DE35's codemode tool puts it into its
    run document. Task documents end with their task, so the fixture
    returns the record it read with its answers. `all_tools` keeps the
    first tool of an identifier two names share, as Pi's prelude does;
    how pipy's prelude reaches the second tool (by its own name, as the
    ordinary loop does) is DE35's.

Coordinator (2026-12-08): decisions 15 (Python spelling of the
discovery values; DE34e declares it) and 16 (the `pi_codemode__` prefix,
which DE38 takes over) are accepted. With DE34b's `DurableToolApi.agent()`
the fixture task of decision 18 can become the tool form; that is left to
DE34e. (DE34e did it: decision 22.)

## DE34d acceptance

`tests/durable/test_host_tool_search.py`, the MCP server the fake stdio
server as a real child process:

- **The host's registry.** `open_host_agent` installs the `tool-search`
  extension last when a deferred MCP tool or a deferred extension tool is
  registered (`tool_search`: model-only, replay-safe, implementation
  `pi.tool-search.tool_search`); with only direct and `codemode` tools
  nothing is installed; a workspace tool named `tool_search` or an
  extension named `tool-search` keeps its name and tools.
- **Memory and SQLite.** The host's registry under a scheduler: the first
  request offers `greet` and `tool_search`, `tool_search` loads
  `mcp__srv__echo`, the next request appends it and the model calls it
  once on the server; a reopened SQLite session offers it from its first
  request and the model calls it without searching.
- **Headless and RPC.** `pipy durable start` loads and calls the deferred
  MCP tool (the catalog row of `tool_search` is `safe`), a profiled
  `resume` reopens under the same catalog without a request; a reopened
  `pipy durable rpc` offers the loaded tool from its first request; a
  SIGKILL right after the search result's commit (it blocks after the
  kill) is followed by a headless `resume` that does not search again,
  offers the loaded tool and calls it once. `--no-tools` loads nothing.

Without the change 7 of its 11 cases fail (the four that pin that nothing
changes pass). `test_host_agent.py`'s exposure case now also lists
`tool_search` for its deferred workspace.

### DE34d decisions (2026-12-08)

23. **A workspace's own `tool_search` keeps its name.** As the host leaves
    out a later tool with an earlier name (extensions before MCP), a
    workspace extension tool named `tool_search` stays the tool of that
    name and the host installs no second one; an extension named
    `tool-search` is not replaced (installing by that name would drop its
    tools). Both decide at open, with the rest of the catalog.
24. **The catalog changes, no migration.** `tool_search` is a registry
    tool, so it joins the catalog a product session binds (DE24e2b). A run
    created before DE34d with deferred tools reopens under another catalog
    and is refused (`incompatible`), as for any redeclared tool; pipy has
    no users and keeps no compatibility shim (AGENTS.md). Runs without
    deferred tools bind the same catalog as before.
25. **`codemode` stays as DE24e2a left it.** The host takes each MCP tool's
    configured exposure, so a `codemode` tool is `callers=("tools",)`: not
    deferred, not loadable by `tool_search`, and it brings no
    `tool-search`. Only `mcp_tool` without an exposure (the port's
    declared one) reads `codemode` as `deferred`, which `tool_search` can
    then load. Both stay until DE35's code mode tool.
26. **Memory through the host's registry.** Product sessions (the headless,
    TUI and RPC hosts) are SQLite only; the Memory case runs the host's
    agent source under a scheduler on Memory, as DE34b's cases do.

DE34d review (`claude-review-loop`, Opus 5.5, effort high, baseline
`ce0af861`, both commits including the `read` switch): round 1
SUGGESTIONS_ONLY, one suggestion: the slice row still said `codemode`
"stays `deferred`"; reworded to point at decision 25. The loop converged.

## DE34e acceptance

Phase `tool-search-v1`: the manifest
`tests/fixtures/durable/tool-search-v1.manifest.json` pins the Pi sources
(`search.ts`, `tool-search/*.ts`, `search.test.ts`, `tool-search.test.ts`,
the test support modules, Node SQLite, the source resolver) and the native
closure; `scripts/durable_tool_search_comparison.py` reruns both Pi
captures over a verified reference in the pinned runtime and compares them
with the committed fixtures (0 equal, 1 mismatch, 2 invalid); the native
tests of the closure compare native with the same fixtures.

- **Ranking.** `tool-search-rank-v1.expected.json` (DE34a's 40 `tokenize`
  inputs and 118 rankings) is recaptured on Node 26.13.0 (ICU 78.3,
  Unicode 17.0); every value equals the 26.14.0 capture, only the recorded
  runtime changes. `tests/durable/test_durable_search.py` compares native
  with it as before: all 118 rankings exactly, the `tokenize` terms except
  the nine declared inputs of decision 3.
- **The scenarios.** `scripts/durable_reference/cases/tool-search.mts` runs
  Pi `tool-search.test.ts`'s six cases and an `errors` case (empty and
  blank query, limits `0`, `-2`, `1.5`, then limit 2 with an extra
  argument) over the faux provider on MemoryStorage and Node SQLite (the
  SQLite transcript read again after a reopen; the case refuses to print
  when they differ). The capture is
  `tests/fixtures/durable/tool-search-v1.expected.json`.
  `tests/durable/test_tool_search_comparison.py` runs the same steps
  through the native durable host on Memory and SQLite (its transcript
  read again after a reopen) and compares, per scenario, each request's
  offered tool names, the `tool_search` declaration the model receives
  (name, description and parameters, byte for byte: decision 13), the
  offered, deferred and callable tools and `modelTools` at each step, every
  tool result (text, `isError`, `details`), the `pi.system` tool changes,
  and the `pi.tool` task endings; Pi's Harness reports are checked on the
  capture alone (none).
- **Negative controls.** An edited capture (a `modelTools` step, a
  request's offered tools) fails; without the declared-difference mask the
  `errors` case fails; the phase script's tests turn a changed ranking or
  scenario into exit 1, and a drifted runtime, an unverified reference, an
  existing output entry or invalid Pi output (not JSON, duplicate keys,
  `NaN`) into exit 2, leaving no driver copy in the snapshot.
- **The fixture tool.** DE34c's cut tests run with a model-only fixture
  tool instead of a fixture task (decision 22), on Memory and SQLite with
  the SIGKILL before and after the record's commit.

Without the change `test_tool_search_comparison.py` and
`test_tool_search_phase.py` fail at collection (no capture, no script); a
native mutation that renders the error as Pi does, without the mask
adjusted, fails the declared-difference count.

P35 (deferred discovery) and U54 pass: DE34a–c port the ranking, the tool
and the discovery values, and this phase compares them with Pi. They close
when a delivered revision carries `just test-full` and the pinned chain
(the coordinator's integration). P38's discovery half (globals in a
running script) stays with DE35–DE37.

### DE34e decisions (2026-12-08)

19. **The phase attests Pi; the closure's tests attest native.** As the
    selected model cases and DE29i, the phase script reruns the Pi side
    over a verified reference and compares it with the committed captures;
    native equality is what the closure's tests assert under `pytest`. The
    script does not run native pytest itself (the coordinator's gates do),
    which keeps its child processes to the two Node runs.
20. **The pinned Node.** The runner's Node is 26.13.0; the host had
    26.14.0. As R15-3, the official `node-v26.13.0-darwin-arm64.tar.xz`
    (SHA256 `6f5b3187d9df9fc007e881167905bc7d69ad26450ddc377c83d63256a2495b6e`,
    the release's `SHASUMS256.txt` entry) first on `PATH` ran the
    reference and both captures. This supersedes decision 10: the ranking
    fixture now records the pinned runtime; its values did not change.
21. **Declared differences, closing.** Everything Pi and native compare in
    this phase is equal except:
    - Tokenization of unspaced scripts (decisions 3, 9, 14): the nine
      `tokenize` inputs pinned in `test_durable_search.py`; the declared
      ranking differences are an empty list.
    - Thrown errors (decision 11): Pi renders `[error] <message>` and ends
      the tool task `failed`; native renders `[error (tool_error)]
      <message>` and ends it `completed`. The test masks exactly these and
      requires five of each in the `errors` case.
    - Python spelling of code mode discovery (decisions 15 and 16):
      Python declarations, identifiers with a keyword's trailing `_`,
      `search_tools`/`describe_tool`/`describe_namespace` with keyword
      arguments and snake_case error messages, the section's Python
      wording, and `pi_codemode__` for `pi.codemode.`. These values are not
      in the phase's capture (Pi's are TypeScript text); DE34c's tests port
      Pi's cases structurally, and DE35–DE38 own the script-facing side.
    Decision 13 is not a difference: the declaration is Pi's byte for byte.
22. **The fixture tool form.** DE34c's fixture task (decision 18) is now a
    model-only, replay-safe registry tool: its call reads
    `api.agent().callable`, stores the start record in the `pi.tool` task's
    document with `api.commit` in its first commit and answers from the
    stored record (as `details`). The model calls it through the durable
    host of DE34b's tests; a rerun after the cut is the replay-safe tool
    task's rerun, which reads the record stored before the SIGKILL or, cut
    before, records the changed registry. The test is the closer stand-in
    for DE35's codemode tool; the change stayed in the test.

DE34e review (`claude-review-loop`, Opus 5.5, effort high, baseline
`253be719`): round 1 SUGGESTIONS_ONLY (the native trace's `reports` was a
constant, now compared on the Pi capture alone; the DE34a text named the
old runtime, now notes the recapture); round 2 on that delta found one
Warning (the negative controls edited the shared capture through a
shallow copy), fixed with deep copies and a check that the capture is
unchanged; round 3 CLEAN. The phase script exited 0 on the final revision.
