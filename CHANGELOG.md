# Changelog

All notable changes to pipy are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/); `/changelog` renders these
entries oldest-first, and a version bump shows the new entries at startup.

## [Unreleased]

### Durable: following Pi 1.12

pipy durable now follows the current Pi release instead of staying on 1.5.0.
The [1.12 bridge](docs/specs/2026-12-28-durable-release-1.12-bridge.md) lists
what is ported and what is missing.

- `just durable-upstream` shows which Pi release pipy durable is compared with,
  which one it ports, and the newest one published.
- A compaction or branch summary that stopped at the model's output limit no
  longer counts as complete. Before, its missing end was lost from the context
  without a word; now the compaction fails and keeps the context. A durable
  session names the reason: "Summarization hit the token limit; the summary is
  incomplete".
- Claude models (Anthropic and Bedrock) may write longer answers. Every
  request asked for 4,096 tokens, so long answers and summaries were cut off.
  The limit now comes from the model's `maxTokens`. It shrinks when the context
  window gets full, and to what the request's timeout leaves time for: 10,500
  tokens with the default five minutes, because these requests do not stream.
  Raise `httpIdleTimeoutMs` for longer answers. For Claude models with a
  thinking budget, the budget now stays below the limit, as the API requires.
- File tools take a path as it is written, in durable and ordinary sessions.
  Before, a leading `@` was dropped and Unicode spaces became plain ones, so
  `write` to `@types/a.ts` or to a name with a no-break space reached another
  file. `write` never changes a name now. `read` and `edit`, and in ordinary
  sessions `ls`, `grep`, `find` and `@image:`, try the path as written first
  and then the spellings a model commonly gets wrong; messages name the one
  found.
- A durable JSONL store opened with `fsync` also flushes its directory. A power
  loss could keep a commit and lose the name of the file it had just created,
  and the store then refused to open.
- Listing a directory no longer fails when an entry is removed meanwhile.
- A changed prompt section or tool is sent alone. Before, one change in the
  middle, or only another order, removed and sent all sections or tools after
  it again, which cost tokens and the provider's prompt cache.
- More provider failures are retried, and some that a retry cannot help are
  not, in durable and ordinary sessions. More overflow messages are recognized.
- A durable session prepares the images of tool results before it stores them,
  as the ordinary session does. An image that was too large or damaged, from an
  MCP server, an extension or a tool an SDK caller passes, made every later
  request of the conversation fail.
- A durable tool call that a crash cut off and that runs again reports its time
  from the first run on, not only the last one's.
- `read` names the image file it read (`Read image file a.png [image/png].`).
  That the model takes no images is a detail of the result, not its text, which
  stayed wrong after a switch to another model.
- `tool_search` finds a tool by the parameters its schema keeps under `$defs`,
  as many MCP servers do. A script's search within one namespace no longer
  matches every tool through the namespace's own description.
- Code mode warns when the text a script got from a tool was cut, and names the
  file with the whole text.
- When the model calls a tool directly that only scripts may call, the error
  says how to call it from a script.
- A script whose deadline passed while pipy was not running now lists the calls
  it had made.
- A script that runs `bash` gets the command's whole output, up to 1 MiB. It
  got only the last 2,000 lines or 50 KB, as the model does.
- When a shell command timed out only because a background process still held
  its output, the message now gives the exit code of the shell itself.
- Aborting a durable conversation returns the queued inputs it withdrew, so a
  host can hand them back. An input submitted with `on_abort="keep"`
  (`onAbort: "keep"` in a draft) stays queued.
- A conversation can have its own compaction settings
  (`AgentChange(compaction=...)`), also per model.
- The status of a waiting compaction retry says since when it waits
  (`from`), and the key of an untagged prompt section may be any text.
- An extension's `onRunEnd` hook sees every end of a durable run: with or
  without an answer, why, and from which entry to which.
- The details of a script's tool calls name the file that `write` or `edit`
  changed. Before, a call with long content lost its path to the cut. Other
  tools can name what they acted on with `subject`.
- A durable task can sleep until an answer arrives from outside (signals),
  without a process running meanwhile, and says afterwards why it woke. It can
  wait for the first of several tasks (`"policy": "any"`), and a submission can
  signal a task when it settles (`notify`).
- A durable `beforeTool` hook can hold a call until an answer arrives, for
  example an approval, or until a deadline: it returns
  `{"sleep": {"signals": [...], "until": ...}}`. The call has not started
  meanwhile, and the wait survives a restart.
- Durable scripts can ask what a tool takes and returns: `api("github")`,
  `api("read", "github.get_me")` or `api({"query": "open issues"})`. The prompt
  therefore no longer carries every tool's declaration, only names and one line
  for each namespace. `codemode.inlineBudget` is `0` in durable sessions; set it
  to get declarations back.
- Scripts reach a tool in any spelling, in durable and ordinary sessions:
  `tools.Bash` calls `bash`, and `tools.mcp__github.get_me` or
  `tools.mcp.github.get_me` call `mcp__github__get_me`.
- A durable script that is running during this upgrade ends with an error,
  because the script environment changed. What its tool calls did stays done.
- A durable tool can sleep until an answer or a time comes, for example until
  a build has finished: it returns `ToolPark(signals=..., until=...,
  checkpoint=...)` and runs again when it wakes. No thread waits meanwhile, and
  the sleep survives a restart. Its optional `cancel` cleans up when the call
  is aborted. If the tool's declaration or implementation name changed
  meanwhile, its `cancel` does not run and the session reports the call that
  was not cancelled.
- A durable tool can start other tools without waiting (`api.start_tool(...)`)
  and sleep until they end: `ToolPark(on=[call.task_id, ...])`, for all, the
  first, or until one fails. Started calls and subagents go on while the tool
  sleeps, also across a restart. Before, a tool could not sleep while a call or
  a subagent of its own still worked.
- A tool that is not replay-safe and sleeps until its own calls end no longer
  stays held after a crash. A call that was running when the process died was
  refused in the next one; now it runs again or ends as interrupted, by its own
  replay policy.
- A durable SDK run whose tool creates a conversation of its own is no longer
  reported as held while the tool works; one `resume()` ends it. A write to that
  conversation is refused (`not_supported`), as an input was. Before, it was
  stored, and the session could not be opened again.
- A durable script sleeps too: while it waits only for calls that sleep, for
  example for an approval, no worker runs for it, also across a restart. It
  goes on with the first call that ends. `timeout_ms` still counts from the
  script's start.
- A durable script can call a tool that arrives later, for example of a server
  that is still connecting. An extension names such a group with
  `pending_namespaces`; the call waits for the tool, a minute at most.
- An `onYield` hook can let tasks decide whether a durable run's answer stands,
  and an `afterTools` hook can start tasks after a round of tool calls that may
  end the run: both return `{"tasks": [hook_task(task, input), ...]}`.
  `hook_task` (in `hook_tasks`) replaces `run_end_task`.
- `ConversationTranscript` shows one gap for one run of missing entries and
  keeps the `earlier` marker.
- The comparison with Pi runs against the real 1.12.0 in every phase
  (`docs/durable-reference.md` names the older parts that stay). The durable `powershell` tool
  switches PowerShell's telemetry off, as Pi 1.12 does.
- The cost of output tokens is computed in the order Pi 1.12 uses, which
  changes at most its last digits.

### SDK: own tools and models without internal imports

- A program that embeds durable sessions gets everything for its own tools and
  models from `pipy_harness.sdk`: `ToolDefinition`, `ToolExecutionResult`,
  `ToolRegistration`, `ProviderResult`, `ProviderToolCall`, `HarnessStatus`,
  `GenerationRetry`, `AgentUserMessage`, `ProductContent` and `ImageContent`.
- `custom_provider_profile` runs a durable session on a model the program
  provides itself. `catalog_provider_profile` runs one on a model of pipy's
  catalog with pipy's own login, also on a model newer than the catalog. The
  [SDK guide](docs/sdk.md#your-own-tools-and-models) has a complete example.
- `pipy_harness.sdk` also has `AgentAssistantMessage` and
  `AgentToolResultMessage`, so a program tells the messages of a conversation
  apart with `isinstance`. The SDK guide now says
  [which fields a program may read](docs/sdk.md#reading-a-conversation) from the
  history, the progress of running tools and a run that did not complete.

### Tests

- The full test suite needs less time and CPU and depends less on how busy the
  machine is. With four workers a full run took 32 instead of 39 minutes and
  24 % less CPU time, although the machine was busier. On macOS the test process
  flushes its stores with `fsync` instead of `F_FULLFSYNC`
  (`PIPY_TEST_PRODUCT_FLUSH=1` restores the product's flush), code mode tests share one compiled runtime, and tests move a
  clock or wait for an event where they waited for real seconds. See
  [round 4](docs/specs/2026-11-30-test-speed.md#round-4).
- Tests that interrupt a child process also pass when pytest runs as a shell's
  background job (`pytest &`), which starts it with SIGINT ignored.
- Three tests that failed on `main` pass again: two read an interrupted tool
  receipt that is now stored as a change, and the closure of
  `codemode-replay-v1` names every test module it loads.
- `tests/durable/test_parks_sigkill.py` kills the process (SIGKILL) while a tool,
  a gate or a script sleeps, below a waiting tool, after an answer was stored,
  and around a run's end. `test_earlier_stores.py` opens sessions that pipy
  wrote before it moved to Pi 1.12.
- Two durable tests (`test_cli_output.py`, `test_product_values.py`) pass again:
  their tool returns a real image. An unreadable one is left out of a result
  since images are fitted.
- The provider catalog probe expects the smaller thinking budget Claude models
  get since their output limit follows the request timeout.
- `just durable-repin` re-pins the durable fixture manifests after a change to
  a file they hash; `--check` only reports. It moves the closures, the parent
  digests and the tool-details inventory's current digests, and never upstream
  references, recorded runs, receipts or measured values.
- Three codemode tests and one overflow-pattern test no longer fail on a busy
  machine: a script's deadline passes once its call has arrived, and the
  pattern is checked by how its CPU time grows.
- The other codemode tests with a time limit (`tests/test_native_codemode_*.py`)
  no longer fail on a busy machine either. A script's deadline covers the start
  of its worker, which can take seconds there. Limits that only end a hang are
  60 s now, and a test of a deadline or an abort lets it pass once the script
  has got that far.
- The same holds for three durable tests of what a script's deadline does to its
  calls: they let the deadline pass by hand.
- The stopped-command shell test without `os.waitid` no longer fails on a busy
  machine. Its writing process can wait more than 100 ms for the CPU, which the
  shell rightly takes for silence, so the test uses a longer grace period.
- DE45h4 repairs finding DE45h3-F1. The completed phase's fresh-process
  `attest()` refused a valid run with "native producer drift": the run
  records `local_shell_record`, which DE44zl imports lazily, and a fresh
  attesting process never loads it. The checkpoint, generation, tool and
  completed phases now share one check at run and in `attest()`. Every
  recorded module must be a `pipy_harness` source module inside the phase
  closure with its current bytes. The record must hold every module the
  attesting process loaded and may add the run's lazy imports. A refusal
  still exits 2. With the verified official Node v26.13.0, the DE45b, DE45c
  and DE45d chains then passed whole on atlas, with every fresh-process
  attest and Pi's `fs.watch` conformance cases. That closes the pinned
  reference chain. The integrated gates must run again on the revision
  that carries the repair.
- DE45h3 records the pinned reference chain and Linux PTY evidence on
  the integrated main `c85357ce`. Linux PTY is closed: the four PTY
  modules pass in a Linux container (45 passed, 0 skipped; `python:3.14`
  pinned by digest, aarch64), so P41 holds with its declared differences.
  The DE45b/c/d chains ran on the official Node v26.13.0 (tarball checked
  against nodejs.org's `SHASUMS256.txt`). DE45b passes whole. The chain
  stays open for finding DE45h3-F1: the completed phase's fresh-process
  `attest()` reports native producer drift after DE44zl's lazy imports.
  It also stays open for a host blocker on studio: Pi's own `fs.watch`
  conformance cases fail while `fseventsd` is saturated. The integrated
  gates are recorded for `c85357ce` (gate 81: 32200 passed, 29 skipped).
- DE45q6 records a night quiet window on atlas (2026-12-16/17) with the
  existing drivers; no product code changes. Both 16 MiB publication
  cells pass (Memory by its paired repeat, 4.84 ms against 3.90 ms,
  1.24x; SQLite 12.39 ms against 11.02 ms, 1.12x), so DE45g's budgets
  pass and D1 is recorded as retained. The WASI cell
  `wasi-journal-reopen/sqlite/100` has its baseline on `ae866625` and
  passes (1.66 s against 5.74 s); `/1000` has two of five baseline samples
  and stays pending-quiet. Eleven more DE45f cells (30 of 80), none
  qualifying. The per-host values are in `docs/durable-watches.md` and
  `docs/durable-tools.md`.
- DE45q7 records a second night quiet window on atlas (2026-12-17/18)
  with the existing drivers; no product code changes. The WASI cell
  `wasi-journal-reopen/sqlite/1000` got four baseline samples on
  `ae866625`: one quiet (408.1 s catch-up) and three noisy. It has three
  of five and stays pending-quiet, with no candidate sample yet. Its
  candidate is now named `dd1809cb`, because DE25e changed the replay
  path. Seventeen more DE45f cells are measured (47 of 80), none
  qualifying; D1 stays retained.
- DE45g7 adds the WASI journal-delivery budget cells
  `wasi-journal-reopen/sqlite/100` and `/1000` to the DE45a2 baseline
  driver and the fanout row of the DE45g receipt: one durable `codemode`
  call on the real pinned guest journals 100 or 1,000 tool results, its
  guest and host are SIGKILLed, and each reopen measures the time to catch
  up (every journaled result delivered once, nothing new launched before)
  and to the stored outcome, with peak RSS. The cells use the 1.25x rule
  with the paired repeat and stay `pending-quiet` until a night run on
  atlas takes the baseline on `ae866625` and five quiet candidate samples.
  The DE45a2 aggregate now requires one host per file and one machine
  record per cell (atlas moved to macOS 27.3 after the first baselines).
- DE45h reconciles the DE45 audit:
  `tests/fixtures/durable/de45h-reconciliation-v1.json` and
  `tests/durable/test_de45h_reconciliation.py` enforce that every P ID
  appears exactly once and every in-scope bridge row is evidenced. Every
  declared difference must be located. Every receipt gap must be closed or
  carried open, every deferred budget cell resolved, and every required
  negative control named with its mutation; no P row may be recorded
  complete while an open item remains. New P24 and P26 evidence: the model
  follows the stored agent through registry changes, and a registry reload
  while a request is in flight hands over at the next request. The
  abort-mark cut's post-abort-write control was not sensitive: a write
  batch, a task write or a run entry after the mark now fails the
  comparison (DE45h-F1). DE45 stays open. Still open: the live path,
  P22's overlapping rounds, the 16 MiB cells and the D1 record, the WASI
  journal-delivery cell, the pinned reference chain (no Node 26.13.0 on
  atlas), Linux PTY and the integrated gates.
- DE45q2 records a further quiet window on atlas (2026-12-15/16) on the
  build with DE45g5's single open scan, on the baselines' Python 3.15.2
  and SQLite 3.53.1. `fanout-reopen/sqlite/32` passes its first set of
  five quiet samples (median p95 21.0 ms against the 19.6 ms baseline,
  1.07x; peak RSS 1.02x), so DE45g-F5 is closed and 14 of the 16 relative
  budget cells pass. The two 16 MiB publication cells stay
  `pending-quiet`: Memory has one quiet sample (5.84 ms, 1.50x the
  baseline) and SQLite none, after atlas rebooted and stayed loaded for
  the rest of the night. Four more DE45f grid cells are measured (19 of
  80), none qualifies, and D1 stays not replaced and retained once the
  16 MiB cells pass.
- DE45g5 compares DE45g-F5's reopen path (32-task SQLite store, reopen to
  the first runnable task) with the pre-switch build by deterministic
  counts: the candidate does less work, not more (88,019 against 212,935
  Python calls, 4 against 12 table scans, 45 against 53 SQL statements,
  one commit each), so F5 is not a count regression. The scheduler's open
  now scans the task and conversation tables once: DE15's ownership
  capture reuses the recovery transaction's scan instead of paging both
  tables again (50,520 calls, 2 scans; regression test on Memory and
  SQLite after a reopen). The Memory 16 MiB publication commit makes the
  same calls and Storage reads on both builds (median 20,585.5 against
  20,579.5 calls, one read), so its one 1.30x sample has no count
  regression behind it. Studio is not the baseline host: F5 stays open
  and both 16 MiB publication cells stay `pending-quiet` until the next
  quiet atlas window measures the repaired build.
- DE45q records the quiet-window measurements on atlas (2026-12-14/15).
  DE45a2 is complete: the SQLite 16 MiB publication cell is a baseline
  (commit p95 11.0 ms, peak RSS 3.99 GB on the pre-switch build); five
  earlier samples taken on Python 3.15.3 stay in the raw file as
  `superseded`, and the baseline aggregate now checks one build and
  machine record over the samples that are not superseded only. DE45f:
  both decisive cells are measured and no workload qualifies (grouped Pi
  gains 8.1% and 6.4% over its serial control, pipy waits for the storage
  line 0.06% and 0.03% of run time), so D1 is not replaced and is retained
  once DE45g's budgets pass (F5 and the 16 MiB cells are open); 65 of 80 grid
  cells stay pending. DE45g: 13 of 16 relative cells pass within 1.25x of
  the baselines; `fanout-reopen/sqlite/32` fails both sets (25.6 and
  25.2 ms against 19.6 ms) and is the new open finding DE45g-F5; the two
  16 MiB publication cells stay `pending-quiet`. On a quiet host
  `progress-linearity/sqlite` passes (2.02) and
  `progress-linearity/memory` fails F4's accepted CPU ratio (2.74), which
  the receipt test now allows for a closed finding's cell.
- DE45g4 adds the DE45g `output-spill` cells on Memory and SQLite (gap
  DE45g-G1, closed): the durable `bash` tool streams below, exactly at,
  one line past and 1 and 2 MiB past the spill thresholds, and nested
  calls return text
  around two images; the retained window and the stored result stay within
  51,200 bytes and 2,000 lines after every chunk, a call spills exactly
  past a threshold into one file holding the complete output byte for
  byte, both images
  stay, and finishing, closing and closing while a call spills leave no
  spill file open and no command running. No cap needed a fix. DE45g-F4 is
  closed as an accepted limit: the per-partial service envelope (about 4
  JSON container visits per 4,096-character block of the answer so far)
  is documented in `docs/durable-deferred-progress.md`; the re-run
  progress cells stay `retry-quiet` (generation CPU ratio 2.82 on Memory,
  2.54 on SQLite, tool path 2.01, under loads of 17 to 30).
- DE45g3 revises the DE45g progress cells (revision 3): the generation
  path runs the preregistered 1,000 and 2,000 chunks and checks every
  run's whole answer; the revision-2 samples stay, marked `superseded`.
  DE45g-F3 is closed; F4 stays open for a per-partial document term shared
  by Memory and SQLite (generation CPU ratio 2.81 on Memory and
  2.75 on SQLite at 1,000/2,000 chunks, `retry-quiet` under
  load). `tests/durable/test_generation.py` stores and reopens an answer
  past the former cap (Memory, SQLite); `tests/durable/test_current_deltas.py`
  counts one revision read per delta write and checks that a rolled-back
  or refused write keeps no state.
- DE45g2 revises the DE45g U18, U19 and fanout cells for the scheduler
  repair: U18 and U19 count whole-table scans of scheduler transactions
  (none allowed), the ended-task cell checks the scheduler mirror keeps no
  record or edge of 256 ended tasks, and fanout records the mirror after
  idle and the catch-up time; the DE45g samples of those cells stay,
  marked `superseded`. All seven pass on studio, so findings DE45g-F1 and
  F2 are closed. `tests/durable/test_scheduler_graph.py` counts Storage
  reads of a run amid idle and ended work (Memory, SQLite), the mirror
  after ended chains, the path load below an ended chain and the reopen,
  plus the review's cases: a wait on a connecting task, tasks moved below
  other owners (new, ending, successive, detached from background work),
  an unsafe wait target, abort requests for ended tasks (one conversation
  read), the recent cache's order and a reopen that places each record
  once.
- DE45g adds the budget acceptance audit:
  `scripts/durable_budget_acceptance.py` freezes the DE45g workloads
  (digest), runs every count and ceiling cell in a fresh child and records
  host, load, peak RSS and raw values; `aggregate` writes
  `tests/fixtures/durable/budget-acceptance-v1.json` with one row per
  workload. On studio (loaded) 15 of 20 cells pass: DE03d1's limits,
  DE27f reads under 5 s and retention equality, U18's read attribution,
  DE28f's thawed tokens and one history read from 1 to 16 MiB with 16
  watchers, output caps and fanout consume-once. U19 fails with findings
  DE45g-F1 (ended tasks stay in the scheduler mirror) and DE45g-F2 (idle
  reads grow with ended rows); both progress cells keep their linearity
  checks but fail the preregistered 1 and 2 MiB generations, which fault
  on a 262,144-character message cap (DE45g-F3), and SQLite generation
  CPU grows superlinearly under load (DE45g-F4, to confirm quiet). Spill
  and nested-image caps are not driven yet (DE45g-G1). The 16
  baseline-relative cells are `pending-quiet` for a quiet atlas window.
  `tests/durable/test_budget_acceptance.py` checks the status rules, the
  frozen digest and that the receipt is the aggregate of the samples. The
  supported load (16 watchers, 16 MiB per conversation, no silent history
  loss) is documented in `docs/durable-watches.md`.
- DE45f adds the group-commit comparison that decides deviation D1:
  `scripts/durable_group_commit_probe.py` runs Pi's conc probe
  (`scripts/durable_reference/group_commit_probe.mts`) on the pinned
  source, the same snapshot with a serial-admission control
  (`MAX_OUTSTANDING` 1, one batch per storage call) and pipy's kernel run
  (`scripts/durable_group_commit_native.py`, which records the Session line
  waits per run) over the frozen grid, under DE45a2's quiet-sample rules,
  and applies the fixed rule. `tests/durable/test_de45f_inflight_d1.py`
  rechecks cancel, observer failure and close during a held storage call
  on Memory and SQLite; `tests/durable/test_group_commit_probe.py` checks
  the rule and that the recorded result is the aggregate of the samples.
  No quiet window opened on 2026-12-13/14, so every cell is
  `pending-quiet` and D1 is undecided.
- DE45e2 closes DE45e-F1: the new
  `tests/durable/test_de45e2_progress_cuts.py` kills each DE45c
  `progress-and-ownership` point (partial/flush, retry deadline,
  poll/cancel, abort mark, owner/child end, boundary/fork) and P27's
  deferred-window kills on SQLite in a child, recovers in a fresh writer
  process and reopens in a fresh reader process, all without
  `PIPY_DURABLE_DEFAULT`. The writer runs the same recovery function as the
  in-process test (one more request, one poll of the same handle and no
  cancel, or at the restart limit one cancel of it, one abort drain, one
  report, a safe tool rerun once and an unsafe one never) and the reader
  sees the same tasks, entries and table digests, read before and after
  each process's own reopen. The six cells
  of the DE45c receipt are complete.
- DE45e audit of P41 and P42 on the released default: the new
  `tests/durable/test_default_entry_point_audit.py` drives every ordinary
  entry point (the editor in a PTY, line mode, `-p`, `--mode json`,
  `--mode rpc`, the SDK) through the DE44 rehearsal driver in child
  processes without `PIPY_DURABLE_DEFAULT`. Each one killed with a request
  in flight refuses a second writer (`busy`), resumes exactly once on the
  next writer (one resend, no second tool effect) and reopens by
  `--session` without a request; `--no-session` runs on Memory everywhere;
  `0` creates JSONL trees while stores still open durably; a backup of a
  closed store restores exactly its history; `-p` and
  `--mode json` print the same output and send the same requests as the
  legacy route (the durable route's missing system message events stay a
  declared difference). Both rows hold; the fresh-process protocol of the
  six DE45c `progress-and-ownership` cut points stayed open (DE45e-F1,
  closed by DE45e2 above).
- `scripts/parity_checks/session_tree_conformance.py` passes again (23 of
  23): its picker checks deleted sessions the script still held open as
  writers, which the writer fence refuses, and compared the picker's chosen
  row with a path. Both failures predate DE44h.

- DE45d audit receipt for P27, P28 and P33–P40:
  `tests/fixtures/durable/de45d-receipt-v1.json` records nine Pi phases
  rerun on the pinned Node 26.13.0, every one passing: completed
  projection, retained reporting, env line scan, env conformance, coding
  tools, tool search, codemode output, codemode models and telemetry. It
  also records the `env-conformance-v1` trace, the native evidence, the
  checklist checks by test name, the declared differences, the deferred
  budget cells, the `wasi-journal` cut points and the privacy sentinel
  matrix; `tests/durable/test_de45d_receipt.py` binds it to the DE45a
  worksheet. All ten rows hold with declared differences.

  New tests:
  - `tests/durable/test_de45d_wasi_journal_cuts.py` kills a code mode
    writer with the real WASI guest at issue, delivery, lost ack, release
    and the stored result, and once more with reordered completions. Fresh
    writer and reader processes recover to the uninterrupted run, keep the
    records committed before the cut, run each tool once and deliver in
    journal order, with Pi's `pi.durable.replay` event for a reattached
    journaled result.
  - `tests/durable/test_de45d_privacy_sentinels.py` plants synthetic
    secret, prompt and output sentinels and finds them in no report line,
    workflow file or committed evidence artifact, and the credential in no
    store byte, live WAL included; store, spill and staging files stay
    owner-only.
  - `tests/durable/test_de45d_codemode_describe.py` ports the last two
    `codemode-describe.test.ts` cases.

  The DE45a2 budget pending entry for DE38 now says it was delivered. No
  runtime change. See `docs/durable-reference.md#de45d-audit-receipt`.
- DE38c2: the pinned code mode models comparison (phase
  `codemode-models-v1`). `scripts/durable_codemode_models_comparison.py`
  runs Pi durable 1.5.0's seven `codemode-models.test.ts` cases and the
  generic-global restart trace of `codemode.test.ts` over a verified
  reference (`scripts/durable_reference/cases/codemode-models.mts`) and
  compares them with `tests/fixtures/durable/codemode-models-v1.expected.json`;
  `tests/durable/test_codemode_models_comparison.py` runs the same scripts
  in Python on Memory and SQLite and equals the capture (results and rows
  in order, stopped waiters, request counts and the high-water mark of
  four, the image note, structured errors, the planted header in no stored
  commit, each child's spend) under five declared projections; the
  manifest records every DE38 declared difference one by one, and a fifth
  concurrent start, a leaked header and a double charge are each reported.
  `scripts/durable_codemode_models_probe.py` calls `classify` and
  `generate_images` once each when OpenRouter auth is configured and prints
  only the operation, model and status (skipped on studio: no auth). DE38
  is closed. See `docs/durable-reference.md#codemode-models-comparison-de38c2`
  and `docs/provider-catalog.md#codemode-model-operations`.
- DE44g limit 8: live provider evidence for the adoption rehearsal.
  `tests/durable/test_adoption_rehearsal_live.py` (skipped unless
  `PIPY_LIVE_PROVIDER=openai-codex`) runs the rehearsal's workflows once
  against the live provider with `PIPY_DURABLE_DEFAULT=1`: print, JSON,
  RPC, the ordinary SDK on SQLite and Memory, the terminal in a PTY, resume
  after a SIGKILL cut, RPC clone and fork, a reopen in another process, a
  migrated session with reverse, a live cancel mid-stream, a retry after an
  injected 503, and one cache key per session on the wire (kept across
  processes, new per child). Every mode held live. The content-free receipt
  `tests/fixtures/durable/de44g-live-receipt-v1.json` (no prompts, answers,
  credentials or identifiers; checked by `test_de44g_live_receipt.py`)
  records the outcomes, durable states, usage and every provider call,
  failed runs included.

- DE45c-R1 repairs finding DE45c-F1: the `headless-cli-v1`,
  `normal-details-v1` and `retained-tool-reporting-v1` comparison phases
  no longer exit 2 with "pure import scope differs". The native headless
  run imports closure modules lazily (host agent, extensions, MCP, tool
  rows) that the comparing process never loads. The three phases now share
  one check at run and in the fresh-process `attest()`: the recorded module
  map holds every module the comparing process loaded and may add the run's
  lazy imports, each a `pipy_harness` or `pipy_session` source module inside
  the phase closure with its current bytes; any other file, a module outside
  the closure, with changed bytes or missing from the record still fails. The three phases pass on the pinned Node 26.13.0, the DE45c
  receipt records the rerun, and P15 holds. No runtime change. See
  `docs/durable-reference.md#de45c-audit-receipt`.
- DE45c audit receipt for P14–P26 and P30–P32:
  `tests/fixtures/durable/de45c-receipt-v1.json` records the Pi provider,
  tool, agent and environment phases rerun on the pinned Node 26.13.0 (the
  details, headless and reporting phases exit 2, finding DE45c-F1), the
  native evidence, the checklist checks by test name, open gaps with their
  owners, the offline wire inventory of every provider family with its
  attempt and charge index, and the pending live path;
  `tests/durable/test_de45c_receipt.py` binds it to the DE45a worksheet.
  New `tests/durable/test_de45c_effect_cuts.py` kills a task writer right
  after the effect-intent commit, the external call and the stored receipt
  on SQLite and JSONL and compares a fresh writer's recovery with a fresh
  reader's reopen; new `tests/durable/test_de45c_fork_usage.py` checks Pi's
  fork-usage observations natively. No runtime change. See
  `docs/durable-reference.md#de45c-audit-receipt`.
- DE45b audit receipt for P01–P13 and P29:
  `tests/fixtures/durable/de45b-receipt-v1.json` records the Pi storage,
  document, task, abort and submission comparisons rerun on the pinned
  Node 26.13.0, the native evidence on Memory, SQLite, reopened SQLite and
  portable JSONL, the checklist checks by test name, declared differences
  and the cells left to DE45f/DE45g; `tests/durable/test_de45b_receipt.py`
  binds it to the DE45a worksheet. New
  `tests/durable/test_de45b_submission_cuts.py` kills a product writer at
  the preregistered admission cuts (before admission, after a busy steer or
  follow-up, after the commit before the acknowledgement) on SQLite and
  JSONL and compares a fresh writer's recovery with a fresh reader's
  reopen. The Pi-attested `task-runtime-b-v1` phase no longer refuses the
  modules its native run imports lazily (`native import drift`). No runtime
  change. See `docs/durable-reference.md#de45b-audit-receipt`.
- Same-host budget baselines for the final durable audit (DE45a2):
  `scripts/durable_budget_baselines.py` runs the DE45g cells without an
  absolute ceiling (DE27f write tail and checkpoint, DE28f publication with
  16 watchers at 1/4/16 MiB, fanout reopen after SIGKILL) one sample per
  exclusive slot, records the host load before and after each sample,
  the heavy-slot commands that ran beside it and proof that it held its
  own slot, and aggregates the median of
  five quiet samples (load at most 2, nothing beside it) of p95 latency and
  peak RSS
  into `tests/fixtures/durable/budget-baselines-v1.json` (raw samples in
  `budget-baselines-v1.samples.jsonl`; samples taken before the overlap
  check are kept and marked superseded). Fifteen of the 16 cells have a
  baseline (the 128-task fanout, both 4 MiB and the Memory 16 MiB
  publication cells were measured in the quiet night of 2026-12-12); the
  SQLite 16 MiB publication cell (no five quiet samples yet), the WASI
  journal cells, DE38 and DE44h are recorded as pending with their owners. The parity inventory check passes on the pre-switch build with
  and without the pinned Pi source. No runtime change. See
  `docs/durable-reference.md`.
- Phase `codemode-output-v1` (DE37d):
  `scripts/durable_codemode_output_comparison.py` runs Pi durable 1.5.0's
  code mode result layout (`formatResult`) over 31 cases
  (`scripts/durable_reference/codemode_output_cases.py`) in the pinned
  Node, with Pi's limits and with the native output bound, and compares it
  with `tests/fixtures/durable/codemode-output-v1.expected.json`;
  `tests/durable/test_codemode_output_comparison.py` runs native
  `format_result` over the same cases and finds it equal under three
  declared projections (a writer's error made one line, a cut that keeps
  whole characters, at most 16 images shown). The native fixture
  `codemode-journal-v1` gains a script with a store write, a call row, an
  image and a cut output, and records the store and the output files of
  every first-attempt trace; both codemode manifests replace `result-and-store` with
  `store-text-form`, `store-at-receipt`, `ordinary-store`, `output-bound`
  and `output-layout`. The durable store, the result, its details and
  output files are documented in the codemode, tools, forks and document
  history pages. P38 passes at branch level. No runtime change.
- Cross-mode adoption rehearsal (DE44g):
  `tests/durable/test_adoption_rehearsal.py` hands one session between
  plain `pipy` (PTY), `pipy -p`, `pipy --mode json`, `pipy --mode rpc` and
  the ordinary SDK, each its own process under `PIPY_DURABLE_DEFAULT=1`:
  a fresh store forward (SIGKILLs with a request in flight, a competing
  writer, a passive viewer, a queued steer, a JSON reopen under `0`
  mid-recovery) and a session migrated with `pipy durable migrate` in
  reverse order, then reversed and reopened under both values. It checks
  messages, durable keys, queue, usage, provider request counts, exact
  binding and that a private sentinel stays out of stderr, lock files and
  settings. Since DE44i the fresh store's path, and since DE44k the
  migrated session's path, runs one built-in tool call in every mode.
  Live provider evidence remains open and blocks DE44h (see
  the DE44 work orders); the migrated path asserts the imported branch in
  the SDK snapshot, RPC, both viewers and the terminal (DE44j).
- Durable parent acceptance (2026-12-10): DE13 (historical blocked
  calls), DE16 (cancellation and close), DE17 (sleep, retry, deferred poll
  and wake, with U50's requested thinking level) and DE40 (portable JSONL
  storage) are recorded as accepted on branch evidence in the evidence
  ledger, the coverage index and the delivery plan; the acceptance becomes
  formal with `just test-full` and the pinned reference chain on the
  integrated revision. P03, P08 and P10 pass and U07 is delivered. Every P row stays `OPEN`
  in the coverage index until the DE45 audit. No runtime change.
- Phase `telemetry-v1` (DE39f): `scripts/durable_telemetry_comparison.py`
  reruns Pi durable 1.5.0's telemetry and report tests over a verified
  reference and compares their normalized traces, events, measurements and
  reports with the committed capture; pytest runs each case natively on
  Memory and SQLite against it, with the differences pinned per case. See
  `docs/durable-reference.md`.
- DE13 parent acceptance (DE13h): actual DE12 and B stores, cut before
  invocation and after the append, reach exactly one correlated result
  through the CLI (SQLite) or SDK (Memory) decision and an ordinary resume.
  Original journal and effect-ledger exports of current stores do the same. The next
  provider request answers the closed round once, and repeated resume,
  reopen and nonce replay add nothing. A changed, missing or added tool
  never runs, and an added tool never enters the saved offer. Unprovable and contradictory calls, including B's sequential
  pre-intent call, stay held. See "Repair paths and the permanent hold" in
  `docs/durable-adjudication.md`.
- The durable RPC crash test closes the running command’s input during teardown and checks that its workspace has no surviving processes.

### Added

- `/export`, `/share` and `/reload` on the ordinary durable terminal
  (DE44zn): under `PIPY_DURABLE_DEFAULT=1` the editor and the line mode
  run them as the ordinary editor instead of showing a notice. `/export`
  writes the ordinary HTML page (default `pipy-session-<session file
  stem>.html`) or, for a `.jsonl` path, the ordinary native branch, built
  from the store: a born-durable store's committed messages
  (`durable-<entry ID>` records, a migrated or forked store's imported
  branch first), a migrated store's tree as its reverse migration would
  write it; record times, compaction summaries, model and level changes
  and labels are not recorded by a durable store and not exported, and a
  migrated store's JSONL export is refused (the migration's own rule:
  no native file with its identity while the store holds it).
  `/share` uploads that page as a secret gist. `/reload` re-reads the
  settings, the editor's `keybindings.json` (now also read at the start),
  the resources and context files and the model list and sign-ins, and
  stores the composed system prompt and tool budget with the session for
  the next run (a reopen and a resumed run too); extensions and MCP
  servers are kept, and the reload says so. `/import` names why it is not
  available (an imported JSONL is a native session; a durable session
  takes one only through a migration). See
  `docs/durable-tui.md#export-share-import-and-reload-de44zn`.
- `/copy`, `/session`, `/hotkeys`, `/changelog`, `/thinking` and
  `/scoped-models` on the ordinary durable terminal (DE44zm): under
  `PIPY_DURABLE_DEFAULT=1` the editor and the line mode run them as the
  ordinary editor and line REPL instead of showing a notice. `/hotkeys`
  shows the ordinary shortcuts with `keybindings.json` overrides, which the
  durable editor now also reads; `/copy` copies the session's last stored
  answer; `/session` shows the ordinary session block (file, ID, name,
  counts, tokens, cost and re-billed cache of the stored answers);
  `/thinking` sets or selects the level and `/scoped-models next`/`prev`
  switch the model, each stored with the session and effective from the
  next run, kept by a reopen and by a SIGKILL mid-run; the scope patterns
  are the `enabledModels` setting. See
  `docs/durable-tui.md#copy-session-hotkeys-changelog-thinking-and-scoped-models-de44zm`.
- `prepare_loadout` beside `tool_search`, durable code mode and SDK tools
  on the ordinary durable routes (DE44zj): under `PIPY_DURABLE_DEFAULT=1`
  an extension tool that presents the loadout beside `tool_search` with
  tools to load presents each round again from the tools the run loaded,
  as the ordinary loop does, and the saved request records it, so a
  recovered round resends it and a committed tool never runs twice. Such
  a store binds each tool with its own declaration and marks its tool
  task support rows `presented` (a new optional field, written only
  then); a presentation removed while a presented call is uncertain holds
  the run.
  Beside durable code mode the presentation is merged with code mode's as
  the ordinary loadout merges them, without the `Codemode:` lines (durable
  code mode lists scriptable tools in its section). An SDK caller's own
  tool with `prepare_loadout` runs it as the ordinary SDK does. Still
  refused by name before any write (`reaching_tools`): a presenter beside
  both durable code mode and `tool_search` with tools to load, one that
  redescribes or hides `codemode`, and an SDK caller's tool with
  `reaches_tools`.
- `!` and `!!` lines on the ordinary durable terminal (DE44zl): under
  `PIPY_DURABLE_DEFAULT=1` the editor and the line mode run a shell line
  as the ordinary terminal does (the `user_bash` hooks, the same shell,
  cwd, environment and output truncation, Escape or Ctrl+C cancelling)
  instead of showing a notice, and a positional `!` line runs instead of
  refusing `commands`. The result is stored before it is shown: a `!`
  line as a `pipy.bash-execution` record whose model is the user message
  the ordinary loop appends (`bashExecutionToText`), so every later
  request, a reopen, a clone and a migrated session's reverse migration
  carry it; a `!!` line as the display-only `bashExecution` record RPC
  `bash` writes (never sent, left out of a reverse migration, which no
  longer refuses such records). A SIGKILL while the command runs or before
  the commit leaves no record; after it the record is shown and sent once.
  The product gains `record_shell` (idle only; on an unseeded migrated
  store it writes the seed first). RPC `get_messages` lists a `!` record
  as the ordinary user message. See
  `docs/durable-tui.md#shell-lines-de44zl`.
- Model, sign-in and settings commands on the ordinary durable terminal
  (DE44zk): under `PIPY_DURABLE_DEFAULT=1` the editor's `/model` (an exact
  reference or the selector), `/login`, `/logout`, `/settings`, Ctrl+P and
  Shift+Ctrl+P (next and previous scoped model), Shift+Tab (thinking
  level), Ctrl+L and Ctrl+T now act as in the ordinary editor instead of
  showing a notice; the line mode runs `/model <ref>`, `/login`,
  `/logout` and `/settings` as the ordinary line REPL. A model or thinking
  change is the durable model switch RPC `set_model` makes: stored with
  the session, effective from the next run, kept by a reopen and by a
  SIGKILL mid-run. A first start without a configured provider no longer
  refuses `provider`: the session starts without a store, says so, and
  `/login` and `/model` configure a model; its first prompt creates the
  store; with `--api-key` but no model it still refuses `provider` (the
  key belongs to the starting model). The product's `configure` refuses
  `imported_history` for a model or a setting on a migrated store whose
  imported history cannot be seeded, so the store stays reversible. The
  startup model follows the ordinary start (the CLI, the
  settings' defaults, the saved `/model` default, an available provider),
  and a reopened store without a CLI model runs on the model stored with
  it. `/reload`, `/export` and `!` lines keep a notice naming them (`!`
  lines run since DE44zl). See
  `docs/durable-tui.md#models-sign-in-and-settings-de44zk`.
- `/mcp` and its changing forms on the ordinary durable routes (DE44zh):
  under `PIPY_DURABLE_DEFAULT=1` the editor opens the ordinary MCP manager
  view, RPC runs `/mcp` with the ordinary `extension_ui_request` dialogs
  (`notify`, a `select` among servers, an `input` for a sign-in's redirect
  URL) and answers `handled`, the SDK sends its notices to the diagnostic
  sink, and the line mode runs `login`, `logout` and `reconnect` too. A
  changed server's tools are bound again within the lifetime from the
  same activated extensions and taken at the next idle admission; a
  changing form refuses by name while a run or compaction is live or
  queued (also typed in the editor during a run), an RPC input or
  `compact` refuses while such a form runs, a `compact` refuses
  `incompatible` while a failed run's kept inputs and such a change both
  wait, and a SIGKILL after the new tool ran recovers without running it
  again. Print and JSON still refuse the changing forms
  (`commands`), and a rebinding the open would refuse keeps the bound tools
  with a notice.
- RPC `get_available_models` on the ordinary durable route, and
  `set_model` and `cycle_model` to a model of an extension's provider
  (DE44zh): a model is listed and selectable when the ordinary RPC lists
  it (its provider available, the ordinary construction building a
  tool-capable port from the extension's factory). On that route a row
  whose port is not tool-capable, such as the `fake` bootstrap model, is
  no longer cycled to. A model switch clamps the carried thinking level
  to the new model, as the ordinary RPC does.
- `before_provider_request` and `before_provider_headers` hooks on the
  ordinary durable routes (DE44ze): under `PIPY_DURABLE_DEFAULT=1` print,
  JSON, RPC, the SDK, the terminal and line mode run the request hooks
  once per provider request, in order and narrowing tools only, as the
  ordinary loop does, and save the request they leave with the run, so a
  retry, a recovery after SIGKILL and a reopen send it again without
  running them. A `user_prompt` rewrite replaces the run's prompt in every
  request of the run and is never stored in the history. A tool they
  withhold is not offered, a model call to it settles `tool_unavailable`,
  and nested calls (`ctx.execute_tool`, code mode's `tools.*` and
  `ALL_TOOLS`) leave it out as the ordinary loop does. The header hooks
  run once per HTTP request, also on the compaction's summary request, and
  nothing they set is stored. Both bind an agent also with `--no-tools`;
  neither refuses `extension_hooks` on an ordinary route any longer.
- `before_agent_start` and `mcp_servers_change` hooks on the ordinary
  durable routes (DE44zc): under `PIPY_DURABLE_DEFAULT=1` print, JSON,
  RPC, the SDK, the terminal and line mode run `before_agent_start` hooks
  once for each prompt that starts a run, before its admission, and send
  the prompt they leave (changed sections, appended text) with every
  request of that run, as the ordinary loop does. The admission stores it
  with the run, so a recovery after SIGKILL and a reopen send it again
  without running the hooks; a run a boundary starts for queued input, and
  a continue, keep it; a prompt queued on an active run runs no hook.
  `mcp_servers_change` runs after `session_start` and before each prompt
  that starts a run, once per change of the extensions' MCP
  registrations. Both refuse `extension_hooks` by name before any store
  write beside the built-in MCP (pass `--no-mcp`; an extension that owns
  `/mcp` leaves none), `before_agent_start` also with a model that takes
  mid-conversation system messages (RPC `set_model` and `cycle_model` to
  such a model answer the refusal and change nothing). With an
  `mcp_servers_change` handler bound, a transition forgets what the
  outgoing session registered, as the ordinary replacement loads the
  extensions again. Only
  `before_provider_request` and `before_provider_headers` still refuse
  on every route; extension messages still drop with a notice.
- Tools that present the loadout and code mode `only` on the ordinary
  durable routes (DE44zb): under `PIPY_DURABLE_DEFAULT=1` print, JSON,
  RPC, the SDK, the terminal and line mode bind an extension tool with
  `prepare_loadout` as the ordinary session presents it: each declared
  tool carries the presented description, a hidden declaration is not
  offered to the model but stays callable by tools and scripts (a hidden
  `model-only` tool becomes unreachable, as in the ordinary loop), and
  the system prompt leaves it out. An SDK caller's `model-only` tool is
  no longer callable by other tools or scripts on these routes. The presented declarations are the store's
  catalog, so a reopen and a recovered run send them; a changed
  description is taken at the next run boundary (a recovered run does not
  offer that tool until then) and a changed hidden set at once.
  `codemode.mode: "only"` no longer refuses `codemode`: the model is
  offered `codemode` and the tools scripts cannot call, except that a
  hidden tool durable scripts could not reach (the `pi_codemode__`
  prefix, a shared script identifier) refuses `codemode` naming it. A `--tools` pattern such as `*` installs
  durable code mode where the ordinary session registers it, and an
  extension's code-mode tool the built-in `tool_search` could load is
  loadable. A presenting tool beside `tool_search` with tools to load or
  beside durable code mode still refuses `reaching_tools`. See
  `docs/durable-tools.md#the-ordinary-tool-catalog-de44l`.
- MCP resource tools, reaching tools and named deferred tools on the
  ordinary durable routes (DE44y): under `PIPY_DURABLE_DEFAULT=1` print,
  JSON, RPC, the SDK, the terminal and line mode no longer refuse
  `mcp_resources` or `deferred_tools`. `list_mcp_resources`,
  `list_mcp_resource_templates` and `read_mcp_resource` are bound where
  the ordinary session registers them (declared, loadable through
  `tool_search` or callable from code-mode scripts), with its declarations
  and results; a deferred tool the selection names
  (`--tools +tool_search,+lazy`) is declared from the first request; an
  extension tool that declares `reaches_tools` runs, each
  `ctx.execute_tool` call a durable keyed call with its own intent and
  receipt, so a recovered run never repeats a reach that committed. An
  extension tool with `prepare_loadout` still refuses `reaching_tools`.
  An SDK caller's own tool that reaches or presents other tools refuses
  `reaching_tools` by name. The explicit `pipy durable` hosts bind the
  catalog they bound before; on every route `ctx.tools` now lists each
  extension or MCP tool with its own declaration (exposure, namespace,
  annotations, output schema, reach) as the ordinary `ctx.tools` does. See
  `docs/durable-tools.md#the-ordinary-tool-catalog-de44l`.
- Line mode under the durable policy (DE44w): plain `pipy` under
  `PIPY_DURABLE_DEFAULT=1` (and a durable store opened under either value)
  no longer refuses `--input-runtime plain|readline|slash-menu|prompt-toolkit`
  (`input_runtime`) or a start without a terminal (`terminal`). As on the
  ordinary route, the terminal editor runs only for `auto` on a terminal;
  otherwise a line-mode REPL drives the same durable session with the
  ordinary input adapter and line-mode renderer (answers on stdout, the
  rest on stderr), so piped prompts are read as lines. Ctrl+C during a run
  aborts it through the product, Ctrl+C at the prompt or EOF ends the
  session, and a run cut by SIGKILL is resumed by the next start. An
  explicit runtime that cannot start refuses with the ordinary message
  before any session write. Differences from the ordinary line mode
  (answers print when they commit, no header or footer rows, the durable
  session's commands) are listed in `docs/durable-tui.md#line-mode-de44w`.
- Extension hooks and commands on the ordinary durable routes (DE44v):
  under `PIPY_DURABLE_DEFAULT=1` print, JSON, RPC, the SDK and the
  terminal run an extension's `tool_call` hooks (before the call's intent
  commits: changed input or a block is stored with it), its `tool_result`
  hooks (the transformed result is the stored receipt) and its `input`
  hooks (the text they leave is the admitted input; a handled prompt
  admits nothing; `@path` and `@image:` references resolve from that
  text, as in the ordinary loop), and a `/name` prompt or typed line naming an extension
  command runs it as the ordinary route does instead of refusing
  `commands` (RPC `get_commands` lists them). A crash before the commit that keeps a hook's result runs
  that boundary's hooks again on recovery, as Pi durable does; after it
  nothing runs again. Hooks for other events (`session_start`,
  `turn_end`, `before_agent_start`, `before_provider_request`, ...) still
  refuse `extension_hooks`, now naming the events. Messages an extension
  queues with `send_user_message`/`send_message` are not delivered by a
  durable session: after each command and after the `input` hooks every
  waiting message is dropped with one notice (`…: N queued message(s)
  dropped`). See
  `docs/durable-hooks.md#ordinary-extension-hooks-and-commands-de44v`.
- Extension messages on the ordinary durable routes (DE44zf): under
  `PIPY_DURABLE_DEFAULT=1` a custom message an extension sends with
  `deliverAs: "nextTurn"` (from a command, an `input`,
  `before_agent_start` or `mcp_servers_change` hook) waits for the next
  prompt that starts a run on print, JSON, RPC, the SDK, the terminal and
  line mode; that prompt's admission stores it after the prompt, in the
  same commit, as a `pipy.custom-message` record whose model is the user
  message the ordinary conversion makes of it, so every request of the run
  and of later runs carries it, a recovery after SIGKILL and a reopen send
  it from the store and no admission places it again. A displayed message
  is shown with its extension's message renderer (the notice line; the
  editor draws the stored record, also on a reopen); RPC `get_messages`
  lists it as a user message, `get_tree`/`get_entries` as a
  `custom_message` entry, `get_fork_messages` not at all. A message not
  committed when the process ends is dropped with it; one a store cannot
  keep exactly (a number with no exact binary64 value in its details) is
  dropped with its own notice.
  A compaction never cuts between a prompt and its record. An extension
  message renderer whose payload copy fails or whose signature raises
  (other than `TypeError`/`ValueError`, which still mean no signature: the
  renderer gets the data alone) now renders its error line, as one whose
  call raises (also in the ordinary session). Steer, follow-up,
  `triggerTurn` and unrouted custom messages and `send_user_message` still
  drop with the DE44v notice. See
  `docs/durable-hooks.md#extension-messages-de44zf`.
- Extension inputs on the ordinary durable routes (DE44zg): under
  `PIPY_DURABLE_DEFAULT=1` a custom message an extension sends with
  `deliverAs: "steer"` or `"followUp"`, one with `triggerTurn` sent while
  no run executes, every `send_user_message` prompt and a command's
  `ctx.send_message` now run on print, JSON, RPC, the SDK, the terminal and
  line mode as in the ordinary session: steers, then follow-ups, then
  prompts, each in the order sent; a steer through the product's steer
  admission (idle, it starts a run), a follow-up once the conversation is
  idle (continuing the run it waited for, without running the
  `before_agent_start` hooks again; an abort withdraws it, a failed run
  keeps it as `afterFailedRun` keeps queued inputs), a prompt as a run of its own once the
  conversation is idle (it meets the `input` hooks and its `@path`
  references as a typed one does). A custom message is
  stored as a `pipy.custom-message` record that is its run's input (JSON
  and RPC events show it as the run's user message, RPC `get_entries` as a
  `custom_message` entry); each input commits on its own, so one committed
  before a crash is never admitted twice and one not committed ends with
  the process. A custom message without a routing (or with `triggerTurn`
  during a run) is dropped with its own notice. See
  `docs/durable-hooks.md#extension-inputs-de44zg`.
- Extension input request parity (DE44zi): under `PIPY_DURABLE_DEFAULT=1`
  the steers, follow-ups and prompts extensions queue now send the same
  requests as the ordinary session. Each starts a run of its own once the
  conversation is idle (no longer a steer joining the active run at its
  boundary or a follow-up continuing it): its run runs the
  `before_agent_start` hooks, and a custom message, like a
  `send_user_message` prompt, meets the `input` hooks and `@path`
  references (its run sends the hooks' text, later requests the text
  sent). The ordinary agent loop's retained steer or follow-up keeps its
  place, an abort leaves the waiting inputs and they run after a failed
  run, as in the ordinary session; a typed prompt's run retains one as
  well, and what `session_start` and `agent_end` hooks queued runs once
  the run ended (the SDK runs each run's event hooks before the next
  input; the editor and line mode also after resuming an unfinished
  run). A custom message whose hooks' text references images is dropped
  by name. A next-turn message an extension input's own `input` hook
  queues joins that input's run (the ordinary loop sends it with the
  following input). A message is routed when the route takes it from the
  outboxes: a `triggerTurn` message an event hook sends during a run is
  taken after the run and starts a run then; one taken at a drain point
  inside a run is still dropped by name. See
  `docs/durable-hooks.md#extension-inputs-de44zg`.
- Extension custom entries on the ordinary durable routes (DE44zi): under
  `PIPY_DURABLE_DEFAULT=1` a command's `ctx.append_entry(custom_type,
  data)` no longer raises `ExtensionCapabilityError`: the entry is stored
  as a display-only `pipy.custom-entry` record once the conversation is
  idle (before the inputs the command queued), never sent to the model,
  drawn by the extension's entry renderer in the terminal, listed by RPC
  `get_tree`/`get_entries` as Pi's `custom` entry and by the completed
  view as a display. It returns no entry ID; data no store keeps exactly
  refuses by name. See `docs/durable-hooks.md#custom-entries-de44zi`.
- Extension providers on the ordinary durable routes (DE44zd): under
  `PIPY_DURABLE_DEFAULT=1` a model of a provider an activated extension
  registers and lists now runs on the extension's provider on print,
  JSON, the terminal and its line mode, RPC startup (`set_model` to one
  still answers `unknown provider/model`) and
  the SDK (a `DurableProviderProfile` of the `extension-provider` row),
  also when the extension's provider replaces a built-in of the same
  name, on Memory, SQLite and a reopened store. The route picks the model
  as the ordinary startup does (`resolve_cli_selection` over the ordinary
  catalog). The prepared request stores the provider, the model and the
  request options (no credentials, no extension); every attempt builds the
  port again from the factory of the provider of that name the route's
  catalog binds, so a committed answer is never requested again after a
  crash and a compaction summarizes with the same provider. A model of
  such a provider the extension does not list (the ordinary custom model
  id) still refuses `extension_providers`; an extension-only model no
  longer refuses `provider`. `before_provider_request`, `before_provider_headers` and
  `/mcp` in the editor, RPC and the SDK (and its `login`, `logout` and
  `reconnect` forms) still refuse by name; the reasons are in the work
  order. See `docs/durable-hooks.md#extension-providers-de44zd`.
- Extension renderers and providers on the ordinary durable routes
  (DE44za): under `PIPY_DURABLE_DEFAULT=1` the durable terminal and its
  line mode draw extension and MCP tools' calls with the renderers the
  ordinary session uses for stored calls (the tools' own renderers, the
  `register_tool_renderer` resolvers, the MCP tools' titles), also for a
  reopened store's history. A model whose provider an activated extension
  registers (the ordinary catalog has the extension's models in place of
  the built-in rows) now refuses `extension_providers` by name before any
  store write on print, JSON, RPC, the terminal and the SDK instead of
  being sent to the built-in provider (a model with no built-in row at all
  refuses `provider`, as before); RPC `set_model` to such a provider
  answers `unknown provider/model`. Messages an extension queues are still
  dropped with a notice. `/mcp` runs as in the ordinary session where it
  has no UI: print and JSON run the status and the usage (notices dropped,
  no run follows), line mode shows them (also for an initial `/mcp`; a
  prompt template or command named `mcp` still comes first); `login`,
  `logout` and `reconnect`, the editor, RPC and the SDK still refuse
  `commands`. The terminal keeps the title of an MCP tool the selection
  excludes. `before_agent_start`,
  `before_provider_request`, `before_provider_headers` and
  `mcp_servers_change` hooks still refuse `extension_hooks` (the reasons
  are in the work order). See
  `docs/durable-hooks.md#extension-renderers-providers-and-messages-de44za`.
- The other extension events on the ordinary durable routes (DE44z):
  under `PIPY_DURABLE_DEFAULT=1` print, JSON, RPC, the SDK and the
  terminal (also line mode) run `session_start` and `session_shutdown`
  (startup, quit and the `new`, `resume` and `fork` transitions),
  `agent_start`, `turn_start`, `turn_end`, `agent_end` and
  `agent_settled` (on the committed events, never for restored history)
  and the `session_before_switch`, `session_before_fork` and
  `session_before_compact` gates (a refusal writes nothing: RPC and the
  terminal answer `extension_refusal`, a declined compaction compacts
  nothing). `user_bash` and `session_before_tree` hooks no longer refuse
  (no durable route runs a shell line or navigates the tree). Hooks for
  `before_agent_start`, `before_provider_request`,
  `before_provider_headers` and `mcp_servers_change` still refuse
  `extension_hooks`; extension providers, renderers and messages and
  `/mcp` stay unbound. The terminal shows the notices of a session
  change's hooks after its redraw. See
  `docs/durable-hooks.md#the-other-events-de44z`.
- Project trust in the durable terminal (DE44u): plain `pipy` under
  `PIPY_DURABLE_DEFAULT=1` asks the ordinary `Trust project folder?`
  question before the durable terminal paints, runs global extensions'
  `project_trust` hooks with the terminal's UI, saves the answer in the
  same trust store, shows the ordinary untrusted-project warning and takes
  `/trust`. The ordinary durable routes (terminal, print, JSON, RPC) now
  activate the global extensions once: the catalog finalizes the batch
  the `project_trust` decision activated instead of activating it again.
- Busy input and streaming in the durable terminal (DE44s): plain `pipy`
  under `PIPY_DURABLE_DEFAULT=1` and `pipy durable tui` keep the editor
  open while a run executes. Enter queues a steer and Alt+Enter a follow-up
  through the product's busy admission (committed before they are shown,
  kept across a kill; a line typed after the run ended or while Escape's
  abort runs waits in memory as the next prompt), shown as the ordinary
  queue from the store; Alt+Up
  withdraws the queued inputs into the editor (Pi durable's
  `Submission.abort`) and Escape does the same before it aborts. The
  run's streamed thinking and text are drawn live from the Session's held
  partial and replaced by the committed answer, never stored as history.
  The async product session gains `queued()`, `withdraw()` and
  `streamed()`. A `/` or `!` line typed during a run runs after it.
- File references on the ordinary durable routes (DE44t): under
  `PIPY_DURABLE_DEFAULT=1` the SDK, print, JSON, RPC (`prompt`, `steer`,
  `follow_up`) and the terminal no longer refuse an `@path` or `@image:`
  reference (`file_references`). It resolves as in the ordinary loop, with
  the same limits and the same `pipy: @… reference skipped: …` line for a
  missing or unreadable file. The session stores the typed text; the text
  with the bounded excerpts is a private record of the submission, written
  in the admission's commit, and every request of the input's run (tool
  rounds and retries included) sends it, also after a SIGKILL or a reopen,
  with the excerpt read at admission. Later turns send the typed text, as
  the ordinary loop does. `@image:` images are stored user images, as RPC
  `images` (DE44n/o). No event, view, `get_entries`/`get_tree`,
  inspection, report, child or reverse export carries the excerpt. See
  `docs/durable-generation.md#input-references-de44t`.
- Durable children of every ordinary history (DE44q): `--fork`, RPC and
  terminal `fork`/`clone` and the SDK's `fork()`/`clone()` under
  `PIPY_DURABLE_DEFAULT=1` no longer refuse `not_supported` for a history
  with tool calls, compaction, labels, a migrated store or extension and
  MCP tools. The child starts with its parent's context at the fork entry,
  as a Pi durable fork does: tool calls with their results (a call cut off
  by the fork entry gets Pi's missing-result error), a compaction's
  summary and the entries it keeps, a migrated store's imported branch
  with its summary, an agent's prompt-section rows as prompt state. Its
  first request is proven equal to the parent's before the child is
  published; a SIGKILL during creation leaves no child or a complete one.
  Labels, recorded bash executions, tasks, usage and queued input are not
  copied. `get_fork_messages` and the terminal chooser list every user
  message that is its entry's only message (a migrated store's imported
  prompts are no fork points unless the seed holds one prompt). A startup
  `--fork` of a branch with system messages still refuses when the child
  would bind an agent (extension or MCP tools, `tool_search`, `codemode`). The ordinary durable RPC answers `get_tree` and `get_entries`
  in Pi's shape (one linear branch of the listed messages, durable entry
  IDs, epoch timestamps). See `docs/durable-session-selection.md` and
  `docs/durable-rpc.md`.
- The durable hosts install durable code mode (DE38c1, Pi durable's
  `createCodemodeExtension` and `codemodeDescription(models)`): under
  `PIPY_DURABLE_DEFAULT=1` the ordinary routes (`pipy -p`, `--mode json`,
  `--mode rpc`, the ordinary SDK with `codemode=CodemodeOptions(...)`)
  install the `codemode` tool where the ordinary session registers code
  mode (`--tools ...,codemode`, `defaultTools`, or an MCP server with
  `codemode` tools while `autoEnableCodemode` is on), and `pipy durable
  start`/`resume`/`tui`/`rpc` install it for such a server. Scripts get
  the five `models` functions from the host's model catalog and native
  transports (credentials from the environment, auth store and
  `models.json`; the
  session's `--api-key` or SDK profile key is not given to scripts), and
  the tool's description names them;
  `CodemodeOptions(models=False)` leaves them out. Without the optional
  runtime nothing is installed (`codemode unavailable: ...`); a workspace
  tool or extension with one of the unit's names keeps it and the unit is
  not installed; `codemode.mode: "only"` refuses `codemode`. The two
  hidden model tools appear in no declaration, listing, search or
  prompt. An MCP tool port keeps the exposure it was published with, so
  a code-mode tool bound without its server's configuration stays
  reachable only from scripts. On the ordinary routes a code-mode MCP
  tool the ordinary `tool_search` could load (a `deferred` server beside
  it, or `--tools tool_search`) is now searchable through the durable
  `tool_search` instead of refusing `codemode`, with or without code
  mode; MCP resource tools that only scripts could call refuse
  `mcp_resources` when code mode is installed. See
  `docs/durable-tools.md#durable-code-mode-in-the-hosts-de38c1`.

- OpenRouter image generation for codemode's `models.generate_images`
  (DE38b3, pi-ai's `openrouter-images` API): the built-in typed catalog
  has four OpenRouter image rows (`black-forest-labs/flux.2-pro`,
  `google/gemini-2.5-flash-image`, `google/gemini-3-pro-image`,
  `openai/gpt-5-image`), apart from the chat rows that accept images, and
  `host_model_operations` registers the native image transport for
  OpenRouter. One `POST <baseUrl>/chat/completions` per call with the
  input in order as one user message and `modalities` from the row; the
  output is the text, then the base64 data-URL images in reply order,
  with the response id and row-priced usage (kept on a malformed reply).
  Credentials, the credential-echo rule, refused redirects, no retry and
  cancellation are DE38b2's, now shared in `model_operation_replies.py`;
  a call cancelled before it is sent sends nothing (also for the
  classifier), and each socket operation times out after 600 seconds.
  See `docs/durable-tools.md#image-transport-de38b3`.
- OpenRouter classification for codemode's `models.classify` (DE38b2,
  pi-ai's TypeSafe System One API): the built-in typed catalog has the
  classifier row `openrouter/~typesafe/jev-latest`, and
  `model_operation_hosts.host_model_operations(catalog_state)` builds the
  model operations port with the native System One transport registered
  for OpenRouter (every other provider stays without classification).
  One `POST <baseUrl>/systemone` per call with Pi's wire shapes (public
  `bool` questions as `noul`, images as `image_url` parts before the
  state), answers, catalog-priced usage and error texts; the key comes
  from the host's auth at each call, and every text the result would
  keep (error message, whole error body, parsed answers and usage) that
  carries a credential (the key at any length, a configured header value
  or token of 8 or more letters and digits), compared by letters and
  digits with JSON escapes decoded at any depth, is withheld or makes the
  call an error; a
  redirect is refused without contacting its target, a failed request
  is never sent again (Pi retries twice; a declared difference) and each
  socket operation times out after 300 seconds. An OpenRouter `baseUrl`
  from `models.json` or a dynamically registered provider (which wins,
  as for chat rows) moves the classifier endpoint with the key and
  headers configured there. The
  shared paid-operation HTTP boundary is `model_operation_http.py`
  (`open_url_cancellable(follow_redirects=False)`). The durable host
  binds the port with DE38c1. See
  `docs/durable-tools.md#classifier-transport-de38b2`.
- Durable codemode paid model calls recover and note their images
  (DE38b6, Pi durable's `callTool`, `countImages` and `formatResult`):
  images `models.generate_images` returned and the script never showed
  give Pi's note with their exact count once (any shown image suppresses
  it), also when a rerun answers the call by reattaching to its key; a
  paid call cut before its issued count, inside its request, after its
  child's receipt, after its journal entry or after the stored outcome
  resumes with one child per key and one request in all, its store write
  applied once; a settled child is charged once, an unsafe child
  interrupted inside its request is never sent again and charged nothing
  (no usage was reported); another operation,
  context or id at a historical key diverges with no new effect. See
  `docs/durable-tools.md#paid-model-call-recovery-and-images-de38b6`.
- Durable codemode scripts call the two paid model operations (DE38b5, Pi
  durable's `asToolCall`, `callTool`, `modelSlot` and `createModelTools`):
  with a typed catalog and a model operations port
  (`CodemodeToolOptions.operations`), `models.classify(model, context)` and
  `models.generate_images(model, context)` are declared after the catalog
  reads and the `codemode` extension installs their hidden tools
  `pi_codemode__models_classify` and `pi_codemode__models_generate_images`
  (open parameters, any structured output, callable only by tools, the
  default `unsafe` replay policy, absent from every listing). Each call
  becomes a call of its hidden tool with the same id, `{model, context}`
  (a missing argument `None`, the model reduced to its provider and id),
  keyed `c<id>`: a row under the public name, replay by reattachment,
  usage charged under the hidden name when the child settles. At most four
  paid calls of one script run at once; the others wait in issue order,
  and a waiter that gets its slot after the script ended admits nothing.
  Paid calls are admitted in slot order and their children run side by
  side (a script's other nested tools still run one at a time); a paid
  call whose admission commit comes after the script ended creates no
  child, and one admitted while the script ended is never started, so
  neither sends a request. A durable tool's `invoke` now runs on a thread
  of its own instead of the event loop's default executor, which the
  session's commits share. See `docs/durable-tools.md#paid-model-calls-de38b5`.
- Durable nested calls settle their execution usage (DE38b4, Pi durable's
  `settle` with `recordUsage`): the usage a nested call's result holds
  after its `afterTool` hooks is stored with the result in the caller's
  `pi.tool.nested-call` document and added to the conversation's
  `pi.usage.tools` under the nested tool's name in the same commit, once
  per call at every depth, a failed call's reported usage included. The
  calling tool's own entry and the chat bucket never take it. A receipt
  stored before a crash is published and charged once when the call
  settles; a reattaching caller charges nothing again. The calling tool
  gets the usage as `NestedToolResult.usage` (also on the ordinary loop)
  and the caller's live slot shows it as `NestedToolSummary.usage`. The
  DE45c receipt's P23 row now holds. The ordinary loop still adds no
  nested usage to the session cost (DEV-13). See
  `docs/durable-tools.md#nested-call-usage-de38b4`.
- The typed host port for codemode's two paid model operations (DE38b1,
  Pi durable's `resolveModel`, `checkClassifierContext`,
  `checkImagesContext` and `modelResult`, pi-ai's `Models.classify` and
  `generateImages`): `model_operations.ModelOperations` hands a trusted
  classifier or image row, a checked context and the call's
  cancellation and telemetry to an injected per-provider implementation
  and never raises for an ordinary failure (a provider without the
  operation, unconfigured auth, a cancelled call, classifier images for
  a text-only model, a transport exception or a malformed provider
  result become an error result in Pi's shape, the first four without
  any transport). `durable/codemode_model_calls.py` resolves the
  script's model by provider and id only (a URL, headers or API on it
  are ignored), rejects an unknown or wrong-type model and a context of
  the wrong shape with Pi's actionable texts in Python spelling before
  any request, and resolves everything else with the whole detached
  provider result, a short summary, the optional usage and an error flag
  for every `stopReason` but `stop`. Scripts cannot call the two
  operations yet (DE38b5 routes them to hidden children; DE38b2/b3 add
  the OpenRouter transports). See
  `docs/durable-tools.md#model-operations-de38b1`.
- Model catalog reads for durable `codemode` scripts (DE38a2, Pi
  durable's `CATALOG_GLOBALS`): with `CodemodeToolOptions(models=
  TypedModelCatalog(catalog_state))` a script calls
  `models.get_models_of_type(type, provider=None)`,
  `models.get_available_of_type(type, provider=None)` and
  `models.get_model_of_type(type, provider, id)` for `"chat"`, `"image"`
  and `"classifier"` rows. The new typed catalog (`catalog_types.py`)
  reads the merged chat catalog plus image and classifier rows (none
  built in until DE38b2/b3), matches provider and id exactly, filters
  availability by configured auth and the account filter, and stops an
  availability read when the call is cancelled. Rows reach scripts as an
  explicit public projection in Pi's keys, without base URL, headers,
  compatibility data or auth state. The reads are declared globals
  (spread, pinned in the start before the host's own); each answer is
  journaled before delivery, a replay answers from the journal, a read
  after the catch-up sees the current catalog. Host globals may not use
  the `models` namespace. See
  `docs/durable-tools.md#model-catalog-reads-de38a2`.
- Declared host globals for the durable `codemode` tool (DE38a1, Pi's
  internal `CodemodeToolOptions.globals`): `CodemodeGlobal(name, execute,
  spread=False)` gives scripts a host function as `name(...)` or
  `namespace.member(...)`, blocking or with `.submit(...)`, in the tool
  calls' id sequence. Names are checked before the guest starts; the start
  pins the `{name, spread}` declarations, never the executors; each live
  call's name, positional arguments (`[]` for an omitted argument,
  `[null]` for `None`, none when they are not durable JSON) and outcome
  are journaled before the script sees the answer, and a replay answers
  from the journal without calling an executor. An executor gets a
  cancel event and no durable API: one killed before its journal commit
  runs again. The guest protocol gains a `global` message, so the
  sandbox fingerprint changes; the codemode module version is 3, and an
  undecided start of version 2 is refused on a rerun. See
  `docs/durable-tools.md#declared-host-globals-de38a1`.
- Settings and resources on the ordinary durable routes (DE44m): under
  `PIPY_DURABLE_DEFAULT=1`, `pipy -p`, `--mode json`, `--mode rpc`, plain
  `pipy` and the ordinary SDK resolve settings and resources as the
  ordinary routes do. Each start composes its system prompt
  (`--system-prompt`, `--append-system-prompt`, `--no-context-files`,
  `--no-skills`, `--skill`) and tool budget (`--tool-budget`) and stores
  them when the store opens, also when continuing one, and in the
  replacement of a completed session transition (new, switch, fork,
  clone: a fork or clone is created with its parent's tool stops, a new
  sibling with the ordinary ones, and each then takes the running
  process's budget); an equal start writes nothing and a run seeded
  before keeps its prompt. A migrated store stores the start with its
  first admission, which seeds the imported history, so opening it with
  only a start leaves it reversible (a model or settings change before
  that admission still writes at once); one whose imported history
  cannot be seeded stores none. Skill, prompt
  template and custom commands expand into the stored input; `--api-key`
  is the starting model's runtime key and is never stored; RPC takes the
  `defaultProvider`/`defaultModel` settings, `--approve`/`--no-approve`
  and `--models` (the `cycle_model` scope); the SDK takes `settings` and
  every `resources` option; the terminal applies the settings theme.
  Before, each of these refused by name. Still refused: file references
  (`file_references`), `--input-runtime` other than `auto`, and extension
  commands (`commands`).
- Image attachments on the durable RPC routes (DE44n): `prompt`, `steer`
  and `follow_up` with `images` (Pi `ImageContent` blocks) are admitted
  on `--mode rpc` under `PIPY_DURABLE_DEFAULT=1` and on `pipy durable rpc`;
  before, they answered `unsupported`. The user message stores them as Pi
  does (`content: [text, ...images]`, a queued input in its inbox item;
  canonical codec version 6, only for a message with images), events and
  `get_messages` show them, and the provider receives them as Pi sends
  them (DE44o): after the message's text in every request whose history
  holds it (a tool round's, a later turn's, the next run's after a failed
  or aborted one), on every provider wire (Anthropic and Bedrock, OpenAI
  Responses and Codex, Google and Vertex, Chat Completions), with Pi's
  `(image omitted: model does not support images)` line for a model
  without image input; a recovered or retried request sends the same
  images. The ordinary image limits refuse
  before admission (`images: unsupported_or_non_image_type`,
  `images: oversized_image`, `images: attachment_budget_exhausted`;
  malformed blocks `invalid_request`), per input; as Pi, a request has no
  image budget of its own. `images.blockImages` sends the placeholder line
  instead. A store holding one refuses reverse migration
  (the native session file keeps the text only). The ordinary non-durable
  `--mode rpc` still ignores `images`.
- Extension and MCP tools on the ordinary durable routes (DE44l): under
  `PIPY_DURABLE_DEFAULT=1`, `pipy -p`, `--mode json`, `--mode rpc`, plain
  `pipy` and the ordinary SDK bind the tool catalog an ordinary session of
  the same invocation offers: the built-in tools, the activated
  extensions' tools and the configured MCP servers' tools, narrowed by
  `--tools`, `--exclude-tools`, `--no-builtin-tools`, `--no-tools`,
  `-e`/`-ne`, `--no-mcp`, extension flags and the `defaultTools` setting
  (the SDK: global extensions, `resources` extension options, MCP with
  `mcp=McpOptions(...)`). Before, these flags and any extension refused
  (`-ne` was required). The catalog is bound in the store's creation
  commit through the explicit host's adapters; reopening with another
  catalog refuses `tools`. `pipy durable migrate stage` binds the same
  catalog with the ordinary default flags (and refuses extension or MCP
  tools on a branch with system messages). Project trust is resolved as
  the ordinary startup resolves it, a global extension's `project_trust`
  decision included. Still refused by name: `codemode` in `--tools` or
  `defaultTools`, an extension that registers hooks (`extension_hooks`),
  MCP resource tools (`mcp_resources`), extension commands, and in the SDK
  `tool_search=True`, `codemode` and `settings`; a code-mode MCP server
  refuses `codemode` while `autoEnableCodemode` is on, as do code-mode
  tools the built-in `tool_search` could load; otherwise they are not
  bound. Extension tools that reach other tools (`reaching_tools`) and a
  selection naming a deferred tool (`deferred_tools`) refuse by name. A session bound with extension or MCP tools does not fork,
  clone or (migrated) reverse yet.
  Reverse export writes a tool result without its structured content, as
  the native session file holds it. See
  [The ordinary tool catalog](docs/durable-tools.md#the-ordinary-tool-catalog-de44l).
- Provider retries inside one durable attempt (Pi `stream.maxRetries`,
  DE45c-R5, P18): the host's `stream.maxRetries` and `stream.maxRetryDelayMs`
  are frozen with the prepared request (`stream` in the prepared provider
  settings, only when set), and for the families pi-ai retries itself
  (OpenAI completions, Cloudflare Workers AI chat, Responses, Azure,
  Anthropic, Google, Vertex) the durable transport sends a request that
  failed with status 408, 409, 429 or 5xx, or as a network failure, again
  before the response opened, with pi-ai's waits; those calls are not stored,
  so a request that always fails is sent `(1 + stream.maxRetries) * (1 +
  retry.maxRetries)` times, as in Pi. The compaction task's summarizer
  request does the same. Codex keeps one call per attempt and the native
  adapters read no `retry-after` header (declared differences); the
  ordinary routes set no `stream` options. See `docs/durable-sleep-retry.md`.
- Extension tools report usage (Pi `AgentToolResult.usage`, DE45c-R5, P19):
  `ToolResult(..., usage=AgentMessageUsage(...))` is stored with the result
  and, on the durable route, added to `pi.usage.tools` under the tool's
  name (a total stops at `2**53 - 1` per counter and at the largest finite
  float per cost); another kind of
  value, a counter past the safe integers or a cost component above `2**53`
  dollars makes the result the error `extension tool error: invalid result
  usage`. `tool_result` handlers see
  `ToolResultEvent.usage` and may replace it with `ToolResultTransform.usage`
  (Pi `ToolResultEventResult.usage`). See `docs/extension-api.md`.
- Tool usage settlement (Pi `AgentToolResult.usage`, DE45c-R2): a tool may
  report the spend of its own execution as `ToolExecutionResult.usage`, and
  an `afterTool` hook may replace it (`AgentToolResultTransform.usage`;
  none keeps the tool's). The result message carries it (session JSON,
  automation events and canonical codec version 5, only when set), and the
  durable tool task adds it to the conversation's `pi.usage.tools` under
  the tool's name in the commit that appends the result. Extension tools
  report usage since DE45c-R5. See `docs/durable-tools.md`.
- Provider-reported cost totals (Pi `Usage.cost.totalFromProvider`, U61,
  DE45c-R2): an OpenRouter answer with complete usage accounting (on
  OpenRouter, an OpenAI-compatible or an Anthropic Messages model whose
  provider is `openrouter` or whose endpoint is on `openrouter.ai`) stores
  OpenRouter's billed total as `cost.total` with `totalFromProvider: true`;
  the component costs stay catalog estimates, and the ordinary run's cost
  total adds the billed amount. A billed amount above 2^53 dollars is not
  kept, so every sum stays finite. The flag is written only when
  true, in the session JSON, durable answers (canonical codec version 5)
  and `pi.usage`, which keeps a key's first flag while adding later totals,
  as Pi does. See `docs/durable-generation.md`.
- Model tools on migrated sessions (DE44k): `pipy durable migrate stage`
  stores the ordinary loop's tool stops (`pipy.tool-stops`, 50 tool
  invocations per run, a failed run on the third malformed call in a row)
  in the stage's creation commit, as the ordinary entry points do for a
  new store. After `activate`, `pipy -p`, `--mode json`, `--mode rpc`,
  plain `pipy` and the ordinary SDK run the built-in tools on the migrated
  session under those stops (before, they opened it only with
  `--no-tools`), and every other opener counts the same way. Validation
  accepts the document and refuses an invalid value; reverse exports the
  tool calls and keeps the document with the retained store. A stage
  written before this change has no stops: the ordinary routes and the
  ordinary SDK open it only when its stored and the requested tool
  catalogs are both empty (`--no-tools` or `tools={}`); stage it again to
  use tools there. See [Ordinary tool stops](docs/durable-tools.md#ordinary-tool-stops-de44i).
- Ordinary durable sessions can fork or clone an idle message history into a new
  SQLite file, start an empty sibling, name a session and switch to another
  compatible store. A fork, clone or new sibling binds the same tools as
  its session and stores the ordinary tool stops (a fork or clone copies
  its parent's `pipy.tool-stops`). On RPC a transition writes no events
  for the target's committed history and `durableKey` is unique per
  session. The startup picker lists JSONL and SQLite sessions under
  either policy and supports rename and confirmed deletion.

- Imported history on every view (DE44j): a session migrated with
  `pipy durable migrate` now shows its imported native branch, read-only,
  before its durable rows in RPC `get_messages` (with
  `get_state.messageCount` and `get_last_assistant_text`) on `--mode rpc`
  and `pipy durable rpc`, in the ordinary SDK's `snapshot().messages` and
  `submit` results, in `pipy durable rpc --read-only` and in
  `pipy durable tui --read-only`, as the terminal already painted it
  (DE44f). `DurableViewer.imported_history()` and
  `DurableSyncSession.imported_history()` read it. Nothing is seeded or
  written by a read; JSON and print keep showing only the current run, as
  Pi. See [Imported history on every view](docs/durable-legacy-migration.md#imported-history-on-every-view).

- Model tools on the ordinary durable entry points (DE44i): under
  `PIPY_DURABLE_DEFAULT=1`, `pipy -p`, `--mode json`, `--mode rpc`, plain
  `pipy` and `create_product_session`/`open_product_session` (omitted
  `tools`) bind the seven built-in tools; `--no-tools` (`tools={}`) binds
  none and `ToolRegistration` mappings bind those. A session these create
  stores the ordinary loop's stops (`pipy.tool-stops`): 50 tool
  invocations per run, after which a call gets the error result `tool
  budget exhausted (limit 50)`, and a run that fails with reason
  `tool_malformed` on the third malformed call in a row. Every opener
  applies them, so a reopened run counts the same way; stores the explicit
  durable SDK creates keep Pi's behaviour (a declared difference from Pi,
  see `docs/durable-tools.md`). `--no-tools` is no longer required; `-ne`
  still is (extensions and MCP stay refused), and `--tools`,
  `--exclude-tools`, `--no-builtin-tools`, another `defaultTools` setting
  and a `--tool-budget` other than 50 refuse by name. The stored system
  prompt lists the skills the read tool can load unless `--no-skills`,
  which refuses on an existing store.
- Ordinary print, stdin and `--mode json` under the durable session
  policy (DE44d): they read `PIPY_DURABLE_DEFAULT` once and select through
  the DE44a selector. With `1`, a new session is a born-durable SQLite store
  in the workspace bucket (Memory with `--no-session`), continued with
  `-c`, `-r` or `--session`; an existing durable store opens durably under
  either value. Print writes the final answer, JSON the session header, the
  committed events and `agent_settled`; JSON refuses `json_events` for a
  store whose history the event projection cannot show (a fork's inherited
  history). Model tools, extensions, `--api-key`, `--name`, the `-r`
  picker, forks, commands or file references in the prompt, and
  `--system-prompt`, `--append-system-prompt` or `--no-context-files` when
  continuing a store refuse by name before any session write (pass
  `--no-tools -ne`). The settings' retry policy bounds the durable
  generation's retries; `--thinking` applies to a continued store as in an
  ordinary run, and `--input-runtime` is checked as at ordinary startup.
  An ordinary SDK observer (DE44c) that reopens a store whose run an
  earlier process left open receives that run from its `agent_start`, so
  JSON recovery writes balanced lifecycle events. Unset or `0` keeps new sessions unchanged. See
  `docs/durable-headless.md`.

- Ordinary `--mode rpc` under the durable session policy (DE44e): it reads
  `PIPY_DURABLE_DEFAULT` once and resolves `-c`, `-r`, `--session`,
  `--session-id`, `--fork` and `--no-session` through the DE44a selector
  before building a host. With `1` a new session is a born-durable SQLite
  store in the session bucket and `--no-session` runs on Memory; an
  existing durable store opens durably under either value. Such a session
  is served by the `pipy durable rpc` server (committed events with
  `durableKey`, busy controls, configuration, `compact`, `bash` records,
  recovery on reconnect) and reports each durable report as one
  `pipy: Durable report: …` line on stderr. The route requires `--no-tools`
  and an explicit `--native-provider`/`--native-model`; `--api-key`, system
  prompt, resource and extension flags, `--approve`/`--no-approve`,
  `--no-context-files` on an existing store, `--name`, `--models`, an
  invalid `--thinking` and durable forks refuse by name before any store
  write, and new inputs needing commands or file references answer
  `unsupported: <capability>`. A JSONL session, or unset/`0` without a durable store,
  keeps the ordinary server. See `docs/durable-rpc.md`.

- Interactive `pipy` under the durable session policy (DE44f): it reads
  `PIPY_DURABLE_DEFAULT` once and selects through the DE44a selector before
  any host exists. With `1` a new session is a born-durable SQLite store in
  the workspace bucket (Memory with `--no-session`); an existing durable
  store opens durably under either value. Such a session runs in the
  durable terminal session of `pipy durable tui` (committed rows, resume,
  Escape, `/compact`, `/tree`) on the DE44c binding, a positional prompt is
  its first input, and `-r` on a terminal opens one picker over both
  session kinds (a picked legacy session opens in the ordinary TUI). A
  migrated session paints its imported branch once above its durable rows,
  also in `pipy durable tui`, read through the new
  `DurableProductSession.imported_history()`. A terminal, `--no-tools` and
  `-ne` are required; `--skill`, `--prompt-template`, `--theme`, an
  `--input-runtime` other than `auto`, `--api-key`, `--name`, forks,
  prompt flags when continuing a store and a command, `!` line or file
  reference in the positional prompt refuse by name before any session
  write, and `/fork`/`/clone` show a notice (an ordinary fork makes a new session file, DE44a2). A JSONL
  session, or unset/`0` without a durable store, keeps the ordinary TUI. See
  `docs/durable-tui.md`.

- Escape in `pipy durable tui` aborts the executing run through the
  product's `abort()` (DE43c4), as Escape aborts a streaming run in Pi: the
  provider request is cancelled or the running tool gets its cancel
  signal, the transcript draws `Operation aborted` from the committed end,
  and the next prompt starts a new run. Escape during `/compact` cancels
  the compaction (`Compaction cancelled`). A refused abort shows the
  product's code and the run continues; Ctrl+C still disconnects without
  aborting. See `docs/durable-tui.md`.
- The durable `codemode` tool lays out a script's result as Pi does
  (DE37c): a header block, the text items, the console output, the error
  with the calls already made and the images. Text past the budget (at
  most 6 400 characters and 950 lines at each end, within the 50 KiB and
  2000-line tool output bound) is cut to its start and end with the whole
  text in `output.txt`; each image is saved to `image-<n>.<ext>` and named
  next to it (16 shown). The files go to one directory per call, recorded
  before the first is written, so a rerun after a crash writes the same
  paths; a missing environment or a failed write is said in the result,
  which is kept. See `docs/durable-tools.md`.
- The durable `codemode` tool keeps what scripts `store()` (DE37a): a
  per-conversation store (`pi.codemode.store`) that a fork sees as of its
  entry. A script loads the values as they were when its call started,
  also after a restart, and keeps each value as written (`1` and `1.0`,
  `-0.0`, integers beyond 2^53). A successful script's writes are applied
  with the call's receipt, so an abort or a restart limit before it
  keeps the store unchanged. Tool registrations gain an `on_receipt`
  hook. `store()` now refuses keys and values holding surrogate code
  points (`ValueError`), also in the ordinary codemode tool; a durable
  call interrupted under the previous sandbox whose fingerprint was
  recorded is refused on its rerun. See `docs/durable-tools.md`.
- A durable `codemode` script gets Pi's values for its tool calls (DE37b):
  a structured tool's value also from an error result, a schema-less
  tool's text without images and within its output limits, and for an
  error the Harness wrote (a blocked or refused call, an interruption, the
  restart limit, a tool that raised) that reason as the `ToolError`
  message. A schema-less tool's `ToolError` carries its text as
  `structured_output`, an empty string for an error the Harness wrote
  (also a call refused by its arguments before it was admitted, live and
  replayed). Every stored outcome lists the script's tool calls
  in `details.calls` (beside `fullOutputPath` when the output was cut),
  and a failed script's "calls already made" are those rows, as in Pi.
  The code mode version is now 2, so a call
  interrupted under the previous version is refused on its rerun. See
  `docs/durable-tools.md`.
- The ordinary SDK under the durable session policy (DE44c):
  `create_product_session` and `open_product_session` read
  `PIPY_DURABLE_DEFAULT` once and select through the DE44a selector. With
  `1`, a session without `tree` is an ephemeral durable product on Memory
  (pass a `DurableProviderProfile` as `provider` and `tools={}`; model
  tools wait for a durable tool budget); an exact path to a
  durable store, or to a migrated tree whose route selects one, opens
  durably under either value, except a store created with model tools,
  which refuses `tools` before any session write (open it with the durable SDK). The lifetime keeps the `ProductSession`
  contract (`submit` returns a `CodingSessionResultSnapshot`, observer
  events, `cancel`, close releases the store) and sends the ordinary
  system prompt. A live `ProviderPort`, tools other than `{}`, settings,
  resources, codemode, tool search, MCP, commands and file references in a
  prompt and the session transitions raise `DurableOrdinaryUnsupported` before any
  effect. Unset or `0` keeps new sessions unchanged. See `docs/sdk.md`.

- `pipy durable start`/`resume` (text output) and `pipy durable tui` show
  each durable report as one line, such as `pipy: Durable report:
  task_faulted reason=threw task=7 kind=app.job extension=tools` (DE39f).
  The task kind and extension are resolved against the loaded extensions
  (`unresolved` otherwise); the exception's message and class name are
  never shown. `--format json`, RPC and the SDKs are unchanged. See
  `docs/durable-telemetry.md`.
- The durable `codemode` tool has a recovery guide and its restart
  evidence (DE36d): a stress test SIGKILLs scripts with sequential and
  submitted tool calls, discovery globals, clock and randomness with 30
  seeds each and reruns them until the call settles, each ending
  with the uninterrupted output and no tool run again for a finished
  call; the native replay fixture `codemode-replay-v1` pins Pi's restart
  and divergence cases on Memory and SQLite with the declared differences
  to Pi. The guide in `docs/durable-tools.md` says what a rerun does, what
  ends it with a divergence and what the model sees, what is never rerun,
  the limits of determinism, and what to do after a divergence (run the
  script again).
- A durable `codemode` call that ends too early after a restart is a
  divergence (DE36c): a rerun whose script ends where an earlier attempt
  went on (it acknowledged that result, or made a later call) ends with the
  stored "took a different path" error "it ended after result <n>, where
  it went on before" instead of the script's output. A code mode worker
  killed from outside while the host lives on ends the call with the
  sandbox failure "the worker ended by signal <n>"; when the host is
  closing within 2 seconds, nothing is stored and the script is replayed
  after the restart. See `docs/durable-tools.md`.
- Durable configuration (DE43c5): `DurableProductSession.configure()` /
  `configuration()`, the same on `DurableSyncSession`, and the
  `set_steering_mode`, `set_follow_up_mode`, `set_auto_compaction`,
  `set_auto_retry`, `set_thinking_level`, `cycle_thinking_level`,
  `set_model` and `cycle_model` commands of `pipy durable rpc` store the
  queue modes, auto-compaction, auto-retry and thinking level in one commit
  to a durable settings document, effective at the next inbox boundary,
  prepare or failed attempt while a run executes and while idle, and kept
  across reopens. A model change rebinds the store's header selection while
  nothing is live (`busy` otherwise); `get_state` reports the effective
  configuration. `abort_retry` keeps refusing `incompatible`.
- `abort` on the durable product (DE43c4): `DurableProductSession.abort()`,
  `DurableSyncSession.abort()` and the `abort` command of `pipy durable rpc`
  mark the conversation's live work and withdraw its queued inputs in one
  commit; the run ends `aborted` (a tool round closes with an error result
  per call). The executing `resume()` runs the cleanup and `abort()` waits
  for it; an idle run ends on the next `resume()` (RPC starts it). The host's
  conversation abort now reaches an ownerless conversation's generation
  root, and the committed view reads the round an abort closed.
  `abort_retry` and the configuration controls keep refusing `incompatible`.
- `pipy durable migrate stage|validate|activate|reverse` (DE44b) moves one
  native JSONL session into a durable SQLite store and back. `--session`
  takes an ID, unique prefix or tree path as the ordinary `--session` does;
  the store defaults to the tree's name with the `.sqlite` suffix beside
  it. `stage` takes the execution profile `pipy durable start` takes. The
  output names the session, the selected store kind, the route generation
  and the store path (none for a `reverse` repeated after the tree is
  selected again, unless `--store` is given); a refusal prints a fixed
  code and DE41's reason. Only a tree in its workspace's bucket is
  migrated.
  Stop older pipy binaries before migrating. See
  `docs/durable-legacy-migration.md`.
  `abort_retry` and the configuration controls kept refusing `incompatible`
  until DE43c5.
- A durable `codemode` call resumes after a restart (DE36b): once the
  rerun has replayed its journal (or, without journal entries, once the
  script's first run waits), it checks every call it holds against the
  call an earlier attempt admitted under the same key, in one read, and
  ends with a stored "took a different path" error at the first one that
  differs (another tool, other arguments, a global where a tool call was
  made), before anything launches. Matching calls reattach to the earlier
  call instead of running the tool again, and the script then goes on
  live. The interim errors "cannot resume: resuming a script is not
  supported yet" and "cannot resume past its journal yet" are gone. See
  `docs/durable-tools.md`.
- Durable telemetry records each phase's `pi.durable.phase.duration` and
  counts live tasks in `pi.durable.tasks.active` (DE39e): a task counts in
  when it is created or loaded at open and out when it ends, close counts
  every live task out, and a reopen counts the live ones in again, under
  the label each was counted in with. A throwing telemetry adapter is
  reported as `host_error` with callback `telemetry` at every call site and
  never changes what is stored. See `docs/durable-telemetry.md`.
- Durable task phases record content-free `pi.durable.phase` spans under
  their task's stored trace when the Session has a telemetry adapter: a
  phase after a reopen or crash joins its original trace and is marked
  `resumed`, phases end with their outcome and a fixed error status, tool
  phases name the resolved tool, and checkpoint, nested-call replay and
  report events land on the running phase. See `docs/durable-telemetry.md`.
- Durable conversation submissions and resets record content-free admission
  spans with an optional telemetry adapter. Generation tasks keep their
  admission traces and links across SQLite reopen. Commit events and tagged
  report counts use the same adapter. See `docs/durable-telemetry.md`.

- A durable `codemode` call ends its script's nested calls when it ends
  (DE36a2): the commit that stores the call's outcome also ends every
  nested call still running, so a script that submits a tool call and
  returns no longer holds its call open, and a call launched as the script
  ends admits nothing. An unexpected internal error ends the call with the
  stored error "Code mode failed: an internal error ended the script."
  instead of a tool failure. A tool call whose task another commit ended
  is stopped before its tool starts, or cancelled if it already runs. See
  `docs/durable-tools.md`.
- The durable `codemode` tool replays its journal after a restart (DE36a1):
  a rerun answers each journaled call as the first attempt did, in journal
  order, without running a finished tool again, checks the sandbox
  fingerprint and every recorded call count first, and ends with a stored
  "took a different path" error when the script diverges. A script that
  ends within its journal now completes after a restart; one that must go
  on past it still ends with an interim error until DE36b. Starts pin the
  script limits and the effective deadline, so a rerun uses the first
  attempt's; a start written by an earlier build is refused. See
  `docs/durable-tools.md`.
- Durable RPC `prompt`, SDK `submit` and `host_tx.submit` accept input while a
  run is active. Input queues as a follow-up by default. RPC accepts
  `streamingBehavior: "steer"` and the SDKs accept a `when_busy` policy.
  A string request ID can be replayed after reopen. SDK admissions
  run in call order: a concurrent input waits for the one ahead and queues,
  also on a run an idle `compact()` drives, instead of refusing `busy`. The
  durable TUI keeps refusing a prompt beside a held run (`busy`). A
  `compact()` called during a run never executes a run that existed before
  its drive and that nobody resumed: if the latest run is still active when
  that run's resume ends, the compaction waits for the next `resume()`. A
  compaction drive does execute the runs a compaction summary starts (its
  own or another pending one's) and the runs their endings start. A
  `resume()` without a selection returns the newest run it executed, also
  one a concurrent compaction summary started. See `docs/durable-rpc.md`.

- Durable RPC and both SDKs accept keyed `steer` and `follow_up` text on
  an active run (DE43c2). A lost acknowledgement can be retried after reopen.
  RPC projects the placed inputs in their committed runs. See `docs/durable-rpc.md`.

- `/fork` and `/clone` in `pipy durable tui` (DE42u1): `/clone` and a bare
  `/fork` fork the bound conversation at its newest entry, `/fork
- In `pipy durable tui`, `/tree` lists the current conversation's ancestry,
  fork points and direct children with their active ranges. Bare `/fork`
  opens a prompt picker. Choosing a prompt forks immediately before it and
  restores its full text to the editor (DE42u2).
- `/fork` and `/clone` in `pipy durable tui` (DE42u1): `/clone`
  forks the bound conversation at its newest entry, `/fork
  <entry-id>` at that entry, and the TUI redraws the fork's view. A forked
  store (also one forked through the SDKs) now paints its inherited
  history once as restored rows, followed by its own, in the writer TUI
  and the read-only viewer, instead of refusing to show it (inherited
  prompts are drawn as prompts; `!` runs come from their display
  entries). An open read-only viewer keeps showing the conversation it
  opened on; reopen it after a fork. Product
  fixes on the way: a fork's completed view places an inherited display
  after the messages the fork keeps (a display recorded during a tool
  round was drawn after the fork's first own message); `fork`/`clone` of
  a migrated store before its first prompt refuse `imported_history` as
  documented (`clone` refused `invalid_request`); the product session no
  longer keeps watches that ended.
- The durable JSONL codec encodes and parses Pi 1.5 commit markers and
  sidecar records. Its Memory preparation resolves document copies before
  publication and supports replay with sequence gaps (DE40a).
- A private portable JSONL Storage (DE40b, not offered by the product):
  `open_jsonl_storage` locks an owner-only store directory, publishes each
  commit call's sidecars before its markers, poisons the instance on a
  failed publication and recovers torn or unconfirmed tails on open.
  DE40b2 reclaims superseded current-only document content and terminal task
  sidecars before receipts. Reopening retries deferred reclamation and
  preserves rewindable document history.
  Sidecar reclamation follows in DE40b2.
- A competing JSONL store creator now preserves the winning owner's lock
  diagnostic. Storage contract and document-history tests cover JSONL
  across reopen, with a seeded comparison against Memory and SQLite (DE40c).
- JSONL process-crash tests cover publication, reclamation and interrupted
  creation, every byte of torn marker and sidecar appends, and Session and
  scheduler recovery on the same restart cases as SQLite (DE40d).
- Pinned JSONL comparison with Pi (DE40e, phase `storage-jsonl-v1`): Pi's
  JSONL storage cases run on Pi and native, and each implementation opens
  the directories the other wrote, comparing file bytes, the order of
  file operations (including Pi's flush order and the single marker append)
  and reads; the remaining differences are declared. JSONL corruption
  errors now carry Pi's messages (`Invalid commit marker`,
  `Invalid document content`, ...). New page
  [Portable JSONL storage](docs/durable-storage-jsonl.md).

- Frozen parity inventory for the final durable audit (DE45a):
  `scripts/durable_parity_inventory.py check` compares the worksheet
  `tests/fixtures/durable/parity-inventory-v1.json` with the plan's P01–P43,
  the release 1.5 bridge's U01–U61, the DE45 checklist and the coverage
  registry. With `--pi-source` it also diffs every export of the pinned
  `@earendil-works/pi-durable` package, every storage/env conformance case
  and every registrar call in its tests. Missing, duplicate or unclassified
  items fail. The worksheet also preregisters the DE45 workloads, SIGKILL
  cuts, projections, D1 decision rule and budgets under a digest recorded
  in the work order. No runtime change. See `docs/durable-reference.md`.
- Private readers for original admission-journal and effect-ledger exports
  bind a historical blocked tool call to its original submission, seed entry
  and attempt on Memory and SQLite (DE13f1). The scheduler can now settle
  the privately verified child with one correlated failure and preserve its
  retained output through reopen, fork history and a parent abort (DE13f2).
  Pass the original local export as `witness=path` to `verify_blocked` or as
  `--witness FILE` to the CLI. The operation acknowledges `applied` or
  `not_applied`. Repeat it with the same nonce and export to recover a lost
  acknowledgement, including after settlement. See `docs/durable-adjudication.md`.

- `verify_blocked(task_id, nonce=...)` and `pipy durable verify-blocked
  --task ID --nonce HEX` (DE13e): an explicit, noninvoking maintenance
  operation that migrates a historical blocked model-tool call with a
  supported stored receipt, including a null-intent receipt bound by the
  call's saved key, to its ordinary settlement. The receipt is preserved
  byte for byte; a private verification audit records the first winner, and
  the store gets a `verification` header marker that older openers refuse.
  Same-nonce replay acknowledges without a profile; C2 and the verifier
  never decide one task twice. Under a changed tool catalog, explicit
  adjudication, verification and resume now refuse a round with an
  unstarted call or a recorded or stored-receipt `terminate`, until the
  saved catalog is restored. See `docs/durable-adjudication.md`.
- A shared read-only classifier for historical blocked model-tool calls
  (DE13d): the explicit adjudication's preflight and commit now name the
  stored evidence class (existing decision, receipt to preserve,
  null-intent receipt, receipt to repair, interrupted, needs a witness, or
  another recovery route). Actual DE12 and B stores, including a B receipt
  that DE12 could not parse, are classified identically on SQLite, a cold
  reopen and Memory without writes. A receipt or intent whose key differs
  from the call's saved key is now held. See `docs/durable-adjudication.md`.
- Native telemetry adapter contract with explicit spans, propagation, metrics,
  NOOP and in-memory adapters, conformance checks and Pi durable’s v1 schema
  (DE39a). See `docs/durable-telemetry.md`.
- Tagged durable reports (DE39b): `Session(on_report=...)` is the one
  report sink and receives Pi durable 1.5.0's tagged `Report` values
  (`durable.reports`): Session failures, listener, phase and migration
  failures, restart-limit and interrupted task endings with `restarts`,
  kept old definitions, extension failures (hooks, wrappers, sections,
  invalid structured output) and host callback failures (`now`,
  `settings`, `env`, `models`, `setTimer`, `onWake`).
  `TaskRuntime.report(error, from_=...)` routes a task's own report by
  source. A raising sink is dropped; a raising clock is reported once and
  wall time serves. Breaking for embedders: `SessionReport`, the
  `reporter` argument and `AgentSource(report=...)` are removed. Product
  hosts pass no sink yet. See `docs/durable-reports.md`.
- Shared session selection and discovery for durable adoption (DE44a):
  `PIPY_DURABLE_DEFAULT=0|1` (absent: `0`, anything else refused) chooses
  the kind of new ordinary sessions; one selector resolves `-c`, `-r`,
  `--session`, `--session-id`, `--fork` and `--no-session` over native
  JSONL trees and born-durable SQLite stores in the workspace bucket,
  following migration routes and refusing ambiguous references (and
  refusing `busy` or `unreadable` while a store is locked or the bucket, a
  session file in it or a store's SQLite files cannot be read; discovery
  is a snapshot and the writer re-checks the selected binding). A private
  activity marker in the writer lock directory, written at activation and
  by the writer at open and close, ranks SQLite sessions by use instead of
  file times. `create_session_store` publishes a new store bound to its
  session ID (under the identity's writer fence); native tree creation refuses an ID another session in the
  directory uses. `open_durable_product_session(..., expected_binding=...)` refuses
  `stale` when the store no longer binds the selection. The durable viewer
  refuses `busy` (instead of `incompatible`) for a store another
  connection holds locked while it is validated. Ordinary entry points do not use it yet; defaults are
  unchanged. See `docs/durable-session-selection.md`.
- Per-conversation execution environments and the environment
  conformance comparison (DE32b7): a host's `Conversations(env=...)`
  builder can give each conversation its own environment from a
  conversation document (Pi example 28; a fork of a `fork="initial"`
  document starts without one until the app assigns it), a task-owned
  child conversation's tool calls get the child's environment, and
  `conversation.configure(AgentChange(cwd=...))` selects where the next
  call's environment is built. The pinned phase `env-conformance-suite-v1`
  (`scripts/durable_env_conformance_comparison.py`) reruns Pi's
  `createEnvConformance` on `NodeExecutionEnv`, and every native case is
  compared with it on both native adapters. No runtime change; defaults
  are unchanged. See `docs/durable-env.md`.
- Bounded listing on the execution environment (DE32b6):
  `env.list_files(path, ...)` on `LocalExecutionEnv` and the fake remote
  lists the files, directories and symbolic links below a directory as
  Pi's environments do (depth first, siblings in byte order, links listed
  but not followed, `.git` and `exclude` names skipped, `hidden`, and what
  git ignores inside work trees: the `.gitignore` files of the directory,
  below it and of its parents, `info/exclude` and the global excludes
  file), stopping with `truncated` at `max_entries`, `max_bytes` or
  `timeout_ms`. Pi's listing conformance cases run on both adapters.
  Nothing in the product calls it; defaults are unchanged. See
  `docs/durable-env.md`.
- Evidence for durable code mode (DE35c): the native trace fixture
  `codemode-journal-v1` pins the deterministic run's probes, the durable
  codemode tool's first attempts on Memory and SQLite and its SIGKILL
  cuts for one start, and passes unchanged under host Python 3.11–3.15;
  its manifest lists the declared differences to Pi's JavaScript code
  mode. `docs/durable-tools.md` describes what a durable codemode call
  finds after a restart. Defaults unchanged; codemode stays opt-in.
- The durable `codemode` tool's first attempt (DE35b):
  `pipy_harness.native.durable.codemode_tool` (`codemode_extension()`)
  ports Pi durable 1.5.0's model-only, replay-safe codemode tool over the
  deterministic run. A call pins its start in `pi.codemode.run` (module
  version, clock, seed, deadline, the discovery record, output budget),
  records the sandbox's fingerprint before any call is admitted, runs each
  tool call as a nested call keyed `c<id>`, and journals every result in
  `pi.codemode.journal` before the script sees it, with the call counts
  the script acknowledged; a call launches only once its count is
  committed. A decided outcome is stored once and returned on a rerun
  without a worker; another module version or a passed deadline ends the
  call with a stored error, and until DE36 brings replay so does any rerun
  of an undecided call. Nothing installs it; codemode stays opt-in. See
  `docs/durable-tools.md`.
- Pi durable's coding tools installable (DE33g):
  `coding_tools.extension.create_coding_tools(images=None)` builds the
  `coding-tools` extension (`read`, `write`, `edit`, `bash`; implementation
  `pi.coding.<tool>`, a declaration-digest revision, `unsafe`, Pi's output
  limits) for an agent registry or a product catalog, and
  `coding_tool(create_powershell_tool())` adds `powershell`. Reference phase
  `coding-tools-v1` (`scripts/durable_coding_tools_comparison.py`) runs Pi's
  tools and pipy's over 70 cases on the same fake environment and image
  fixtures. `write` and `edit` now declare Pi's schema JSON exactly (foreign
  schemas, further properties pass). Opt-in; no product default changes.
- Pinned tool-search comparison (DE34e): reference phase `tool-search-v1`
  (`scripts/durable_tool_search_comparison.py`) reruns Pi durable 1.5.0's
  ranking cases and its `tool-search.test.ts` scenarios in the pinned Node
  over a verified reference, and native tests compare the durable
  `tool_search` with them on Memory and SQLite with a reopen. Declared
  differences: unspaced-script tokenization, the form of a thrown error
  and its task ending, the Python spelling of code mode discovery. The
  ranking capture now records the pinned runtime (values unchanged).
- Per-tool live output windows (DE33f): a durable tool registration with
  `OutputLimits(pi=True)` keeps its running output in a window of its own
  limits (Pi's default keeps the beginning, `retain="tail"` the end), only a
  tail window goes to the execution environment, running output is
  sanitized, and a cut result gets Pi's `truncated` diagnostic
  (`Output truncated to its beginning: …`) instead of `[tool output
  truncated]`, also after a reopen and for an interrupted call. The
  `retained-tool-reporting-v1` comparison now pairs the kept text and the
  diagnostic and drops its two DE33 raw differences. Opt-in; tools without
  Pi's limits are unchanged.

- Watches of the execution environment (DE32b5): `env.watch(targets,
  on_change)` on the local environment and the fake remote reports
  `PathsChange`, `OverflowChange` and `FailedChange` as Pi durable does.
  Python has no native watcher without a dependency, so both poll
  (`LocalWatchOptions`: every 2 s and at most 10 000 directories by
  default), comparing identity, size, modification time and the hash of
  recently written small files. Coverage is established when `watch`
  returns, so a host that watches before it loads cannot miss a change; a
  scan that cannot complete reports `overflow`, a tree past the directory
  limit is refused or fails. `FakeRemote.reconnect()` starts a new server
  in place of a dead one, establishes every watch again and reports
  `overflow`. Pi's watch conformance cases run on both adapters.
- Durable code mode discovery values (DE34c):
  `pipy_harness.native.durable.codemode_discovery` ports Pi durable
  1.5.0's `describe.ts` and the discovery of its codemode tool in Python
  spelling: `codemode_section` lists the callable tools as declarations
  grouped by namespace (`CodemodeNamespace`, longest prefix) within a token
  budget, `discovery_record` builds the start record of a codemode call
  from the agent's callable tools (identifier, sample, `structured`,
  `hidden` for code mode's internal `pi_codemode__` tools, namespaces), and
  `discover` answers `search_tools`, `describe_tool` and
  `describe_namespace` from that record alone with DE34a's ranker, so a
  rerun after a restart answers the same whatever the registry holds.
  Hidden tools never reach `ALL_TOOLS`, search or describe. Nothing uses it
  yet (DE35 adds the codemode tool); defaults unchanged. See
  `docs/durable-tools.md`.
- Deterministic codemode runs (DE35a), the base of durable code mode:
  `start_script()` in `codemode.deterministic` runs a Python script so that
  the same start, seed and results in the same order make the same calls
  and output. The worker gives the guest a virtual clock (the start, then
  the clock value of each result, never backwards; UTC) and randomness,
  hashing and set order from the seed; results are applied strictly in
  their delivery order, one at a time; the worker reports a fingerprint
  before the script runs and the script reports each wait with its call
  count. Nothing in the product uses it yet; codemode stays opt-in and the
  session's codemode tool is unchanged. See `docs/codemode.md`
  (Deterministic runs).
- The fake remote execution environment (DE32b4), for tests and tools
  that must not assume a local file system: `FakeRemote.start()` spawns a
  child Python process that serves this host's files and commands over a
  JSON line protocol under its own file-system id, and `remote.env(cwd=...)`
  is an `ExecutionEnv` whose requests, results and errors cross the pipes as
  data; cancellation is a message. With an output `window` it omits output
  the caller would drop and reports it as `info.skipped` (Pi's rules). Pi's
  file and shell conformance cases run on it. A remote that dies answers
  every pending and later call with `unknown`; it does not reconnect.
  Nothing in the product uses it; defaults are unchanged. See
  `docs/durable-env.md`.
- Durable `write` and `edit` on the execution environment (DE33d),
  opt-in: `pipy_harness.native.durable.coding_tools.file_tools`
  (`create_write_tool`, `create_edit_tool`) reach the file only through the
  call's environment, resolve Pi's tool paths (a leading `@`, Unicode
  spaces), keep BOM and line endings, and answer every failure Pi's tools
  throw (no environment, an environment error, an edit that does not
  apply, an abort) as an error result with a `tool_error` diagnostic.
  `coding_tools.mutation_queue` serializes mutations of one file within
  the process by file-system id and canonical path (a missing file by its
  canonical parent), across symbolic links and environment objects of one
  file system; an aborted call keeps its slot until it settles. Both tools
  are `unsafe`: a cut around the write settles `interrupted` without a
  second write. Nothing installs them; defaults are unchanged. See
  `docs/durable-coding-tools.md`.
- The `bash` and `powershell` tools of Pi durable's coding tools (DE33e),
  opt-in: `coding_tools.bash.create_bash_tool()` and
  `create_powershell_tool()` run a command through the call's execution
  environment with Pi's command prefix, `prepare` hook and timeout rules
  (PowerShell tries `pwsh`, then `powershell`, with UTF-8 output), stream
  the output to the call's retained output (passing the call's window to
  the environment and counting what it skipped), report a spill as a
  `full_output` diagnostic and a nonzero exit as an `exit_code` error
  result, and return Pi's structured output. On a SQLite store the
  store's launch guard reaches these commands, so a command that
  outlives a killed host keeps the store from reopening and the refusal
  names it. Nothing installs the tools; defaults are unchanged. See
  `docs/durable-coding-tools.md`.
- The local shell of Pi durable's execution environment (DE32b3),
  opt-in: `LocalExecutionEnv.exec` runs a string through the shell
  (`shell_path`, `/bin/bash`, `bash` on `PATH`, `sh`) or an argv without
  one, streams each decoded chunk with its stream, validates timeouts,
  tells `timeout` from `aborted`, kills only the command's own process
  group, spills the exact raw output to a `pi-output-*.log` file past
  byte or line thresholds, and fails a call whose spill cannot be
  written. `cleanup` kills every running command. `DurableToolContext.env`
  is now an `ExecutionEnv`. Nothing in the product uses it; defaults are
  unchanged. See `docs/durable-env.md`.
- Running tool rows in `pipy durable tui` (DE42t): a call's row is pending
  from the commit that starts it and shows its committed output (each
  stored progress replaces the previous one), a running `codemode` call's
  nested calls and the child conversation a subagent call names; the row
  becomes the result row when the result commits. A reopen paints a call
  that was running when the TUI died once, with its stored output. A
  parallel round shows one live row at a time, in call order. The
  read-only viewer draws them too; other modes are unchanged.
- The durable `read` takes the image model from the call's phase agent
  (`DurableToolContext.api.agent()`) instead of reading the stored agent
  document; a scheduler without an agent source reads images within the
  defaults.
- The durable hosts offer `tool_search` when they have deferred tools
  (DE34d): `pipy durable start`/`resume`, `tui` and `rpc` install the
  `tool-search` extension when an MCP server or extension registered a
  `deferred` tool, so the model can load it and call it; a reopened run
  keeps the loaded tools. A workspace tool named `tool_search` or an
  extension named `tool-search` keeps its name and no second one is
  installed. A run created before this change with deferred tools binds
  another tool catalog and is refused on reopen (`incompatible`).
  Without deferred tools nothing changes. See `docs/durable-tools.md`.
- The durable `tool_search` tool (DE34b), opt-in: the `tool-search`
  extension (`pipy_harness.native.durable.tool_search`) offers Pi durable
  1.5.0's model-only, replay-safe `tool_search`, which ranks the agent's
  deferred tools and loads the matches for the next request (`add_tools`
  into `modelTools`; their declarations are appended, none removed). An
  empty query or a limit that is not a positive integer is an error
  result. Durable tools can read their phase's agent with
  `DurableToolContext.api.agent()`. Nothing installs the extension yet;
  defaults are unchanged. The DE34a tokenizer keeps a prolonged-sound or
  iteration mark (`ー`, `ｰ`, `ヽ`, `ヾ`) after Hiragana or Han in that run.
  See `docs/durable-tools.md`.
- Pi durable 1.5.0's tool search ranking (DE34a):
  `pipy_harness.native.durable.search.rank_documents` ranks
  `SearchDocument`s with BM25 over the text and the tool name and
  namespace text as separate fields: a query that names a tool ranks it
  first, then tools matching more query terms, then the score, with a
  bonus for a tool whose whole local name is in the query. `tokenize`
  keeps words of every script; text in scripts written without spaces
  (Han, Kana, Thai, Lao, Khmer, Myanmar) becomes character bigrams, since
  Python has no ICU dictionaries. Nothing uses it yet; the ordinary
  `tool_search` is unchanged. See `docs/durable-tools.md`.
- The environment of a durable call (DE32b2), opt-in: the builder passed
  as `Conversations(env=...)` now also builds `DurableToolContext.env`
  for each tool call as it executes (from the conversation's current
  agent `cwd`, so a replay-safe rerun gets the `cwd` at rerun) and the
  `env` of the new `PromptInput`: a durable `PromptSection`'s `render`
  now takes that input (`await render(input)`, Pi's signature).
  `call_env.require_env(context)` returns it or raises. A builder that
  raises fails the call with the fixed `invocation_exception` cause, and
  in a preparation is reported as `HostCallbackError` (`callback="env"`).
  Without a builder nothing changes. See `docs/durable-env.md`.
- The running tool round in the durable modes (DE43f2): the completed view
  (`completed().tools` / `nested_tools`, both SDKs and the viewer) shows
  each call of the open round with its status and committed progress
  (output, details, diagnostics) and each nested call of a running call,
  as Pi's `pi.live` does; `pipy durable rpc` writes `tool_execution_start`
  when a call starts, `tool_execution_update` for each committed progress
  and the nested calls' events with `parentToolCallId`. A subagent call's
  update names its child conversation. A call's start now has its own key
  (`tool:<task id>`).
- The local file system of Pi durable's execution environment (DE32b1),
  opt-in: `pipy_harness.native.durable.env.local.LocalExecutionEnv`
  resolves paths, reads and writes text as Node does, opens binary
  readers that keep reading the opened file after a rename and scan
  lines with the DE32a scanner, pages directories, and returns `Ok`/`Err`
  results with Pi's `FileError` codes instead of raising. Text line
  readers take linear time, and a cancelled directory page keeps its
  entries for a retry. Nothing uses it
  yet; defaults are unchanged. See `docs/durable-env.md`.
- Read-only viewer modes of `pipy durable rpc` and `pipy durable tui`
  (DE43d2, opt-in): `--read-only --store PATH --workspace DIR` (no
  provider or model) opens the store through the read-only viewer beside
  whatever process writes it. RPC writes the writer's events under the same
  `durableKey` from polled committed states and answers the reads from the
  committed view; `prompt`, `bash`, `abort_bash`, `compact` and the busy
  controls answer `read_only`. The TUI paints the store as the writer TUI
  does and sends no typed line. Neither resumes or recovers anything: a
  store a killed writer left is shown as committed until the next writer
  recovers it, and that recovery is shown once. The SDK viewer adds
  `model` and `compacting()`.
- Pi durable's `read` tool on the execution environment (DE33c), opt-in:
  `pipy_harness.native.durable.coding_tools.read.create_read_tool()` reads
  text and images only through the call's environment, gives exactly what
  Pi durable's `read` gives (checked against its captured output),
  reports truncation and continuation as diagnostics, rereads a file that
  changed once, takes the image limits from the agent's model and returns
  the text or image as structured output. Defaults are unchanged. See
  `docs/durable-coding-tools.md`.
- The edit core of Pi durable's coding tools (DE33b), opt-in:
  `pipy_harness.native.durable.coding_tools.edit` repairs `edit`
  arguments as Pi does (reading JSON as `JSON.parse` does), validates
  them, applies the edits keeping BOM and line endings, and answers with
  Pi's text and `EditToolDetails`, now including the unified `patch`
  (jsdiff 8.0.4 format); a failed edit is an error result with a
  `tool_error` diagnostic. The tools on an environment follow in DE33d;
  defaults are unchanged. See `docs/durable-coding-tools.md`.
- Background subagents now run beside the main conversation (DE31i, Pi
  example 22): a background task that starts waiting for child work
  leaves the scheduler's main slot, so the main agent answers while a
  reporter waits for its subagent, and the main agent's `stop` reaches the
  work the reporter waits for. Host aborts of a waiting reporter join its
  run as before. Defaults are unchanged. See
  `docs/durable-conversation-handles.md`.
- Several main invocations (DE31k, Pi `#invocations`): a foreground task
  that waits for child work or for an ownerless conversation now leaves
  the scheduler's main slot as a background one does, so other
  conversations' work runs beside it (its own conversation keeps its
  order), and its waits on an ownerless conversation are served instead
  of refusing `not_supported`. An abort mark fences and signals a run in
  any slot, and a host abort joins the task's run wherever it runs.
  Defaults are unchanged. See `docs/durable-conversation-handles.md`.
- A background task may now wait for, and abort, work of its own
  conversation or of an ownerless one (DE31j): the wait parks it beside
  the main conversation and the main drain runs that work, where it used
  to refuse `not_supported`. Foreground tasks still refuse there (DE31k).
  Defaults are unchanged. See `docs/durable-conversation-handles.md`.
- Opt-in background subagents for durable sessions (DE31f, Pi example
  22): `pipy_harness.native.durable.subagent_background.background_subagent_extension()`
  offers a `subagent` tool with `spawn`, `send`, `stop` and `status`. Each
  subagent is a conversation owned by a background anchor task; a
  background reporter delivers each message, waits for the answer and
  reports it to the main conversation as a follow-up input, once, also
  across a restart. The main conversation's ordinary abort leaves them
  alone, `abort(background=True)` stops them. A task commit can create
  conversation-owned (background) tasks and a conversation owned by such
  a task, and a phase can wait for work below its own conversation. While
  a reporter waits, the main conversation waits too. Defaults are
  unchanged. See `docs/durable-conversation-handles.md`.
- An opt-in foreground `subagent` tool for durable sessions (DE31e, Pi
  example 21): `pipy_harness.native.durable.subagent_tool.subagent_extension()`
  is an extension a host installs in its agent source's registry. The
  tool hands `task` to a child conversation its call owns, running the
  parent's agent without the extension within the tools of the request
  that called it, and returns the child's answer with
  `details.conversationId`; the child's usage stays on the child's
  `pi.usage`, and a restart while the child or one of its tools runs gets
  the same child and submission back. A task commit can `configure` a
  conversation it owns. Defaults are unchanged. See
  `docs/durable-conversation-handles.md`.
- Tool-owned child conversations (DE31d). A running durable tool gets
  Pi's tool API as `context.api` (`DurableToolContext.api`): `commit(change)`
  in its task's commit (where `tx.create_conversation()` creates a
  conversation the call owns and `tx.scan_conversations()` finds it again),
  `details(value)` for running details, and `conversation(id)` for a
  blocking view of the invocation-bound handle (`submit`, `wait`,
  `wait_for_idle`, `abort`). The call's result holds as `completing` until
  its children's foreground work ended; a tool that throws or is
  interrupted aborts that work while the run continues, and a replay-safe
  rerun finds the same child and submission. A task commit reads entries
  of the conversations it owns. Defaults are unchanged. See
  `docs/durable-conversation-handles.md`.
- Image semantics for Pi durable's coding tools (DE33a), opt-in:
  `pipy_harness.native.durable.coding_tools` detects images over a byte
  source, reads header dimensions and EXIF orientation, passes a
  supported image within the limits through or refuses it with an
  `unsupported_image` diagnostic, and prepares images with an optional
  Pillow processor (`images` extra) using Pi's durable algorithm. The
  result is one image block with an `image` info diagnostic. The tools
  themselves follow in DE33c–g; defaults are unchanged. See
  `docs/durable-coding-tools.md`.
- Pinned Pi 1.5.0 comparison for durable compaction (DE29i, parity P30,
  P18, P19). `scripts/durable_reference/cases/harness-compaction.mts`
  captures Pi's Harness in eight compaction scenarios (manual, nothing to
  compact, retried, failed, second, overflow, blocking and background) on
  Memory, SQLite and reopen, and `tests/durable/test_compaction_comparison.py`
  compares the durable product session's `compact()` with it on Memory and
  SQLite with and without reopen. The stored `pi.usage` field spelling,
  recorded here as a divergence at first, is closed by P19u (see Changed
  below); the comparison now matches Pi's spelling. Internally, a
  compaction summary and a conversation reset now share one write
  admission (`write_admission.py`); behaviour is unchanged. See
  `docs/durable-compaction.md`.
- Fork, reset and tree on the durable product session (DE30f). The opt-in
  `DurableProductSession` and the sync SDK no longer refuse `reset`,
  `handoff`, `fork`, `clone` and `tree`: `reset(handoff=None)` and
  `handoff(text)` start a new context (Pi's `pi.reset`); `fork(entry_id)`
  and `clone()` fork the bound conversation and bind the fork in the same
  commit, so later inputs, runs, `completed()` and reopens continue there
  with the parent's context up to the entry; `tree()` and `children()`
  read the conversation tree. They refuse `busy` while a run is active and
  `closed` after close, as `submit` does. The DE30b conversation handle
  gains `tree`/`children`. Defaults are unchanged (the product is opt-in);
  RPC and the TUI still refuse fork, reset and tree.
- Compaction in the durable product session (DE29h). Product sessions
  register a `pi.compaction` definition built from their profile;
  `compact(instructions)` (async and sync SDK) admits a manual compaction
  and returns a `DurableCompaction` once it is terminal, queuing the
  summary for the run's boundary while a `resume()` executes. A new
  `settings` option (`HarnessSettings`, also exported from `pipy_harness.sdk`)
  is the policy source; without it the policy is Pi's with
  `enabled: false`, so default runs start no threshold or overflow
  compaction. A reopened product resumes a live compaction instead of
  refusing `foreign_live_task`. `pipy durable rpc` answers `compact` with
  the compaction result and reports `isCompacting`; `pipy durable tui`
  takes `/compact [instructions]`. See `docs/durable-compaction.md`.
- Durable compaction status in conversation views (DE29g), as Pi 1.5.0:
  views and watches mount `pipy.live` where Pi mounts `pi.live`, so an
  observer sees a compaction listed from the commit that starts it to the
  commit that ends it, a late joiner starts with a summarizing compaction
  and its retry backoff, the value that ends a compaction appends its
  summary or records `compactionFailure`. See `docs/durable-compaction.md`.
- Host conversation handle methods (DE31h, Pi 1.5 `Conversation`). After
  `Conversations.attach(scheduler)`, a host `Conversation` admits any
  draft (`asubmit`, `asubmit_in`; the returned `HostSubmission` reads,
  waits with `await_settled` and withdraws with `aabort`), admits a manual
  compaction (`compact`), aborts and waits for its work (`aabort`,
  `await_idle`), resolves its agent (`agent`) and watches its view
  (`watch`). `Conversations.scan` selects conversations by owner and
  `Conversations(env=...)` with `Conversation.env()` selects one
  environment per conversation (Pi example 28; DE32b builds them). The
  host's conversation abort now aborts a child conversation's generations
  and tool tasks, also after a restart; an ownerless conversation's live
  generation still refuses. Defaults are unchanged.
- Scoped idle checks for durable schedulers (DE31g, Pi 1.5
  `harness-idle-scopes`). The scheduler keeps, per conversation, the live
  ordinary foreground work below it, updated only for the conversations
  above a changed task; `await_idle`, a handle's `wait_for_idle` and kept
  context ranges read it instead of rebuilding the task graph at every
  commit. Kept ranges settle only where idleness flipped and expire oldest
  idle first (also after the clock goes back); an entry commit or an idle
  wait drops an expired range when the host declines timers. The index
  holds only live work, so ended subagent chains leave nothing behind.
  Defaults are unchanged.
- Conversation handles for durable tasks (DE31a).
  `TaskRuntime.conversation(id)` returns an invocation-bound handle of a
  committed conversation (Pi 1.5 `runtime.conversation`). Its
  `submit(draft)` admits a Pi `write` draft in its own commit and
  `submit_in(tx, draft)` inside the task's (or a host's) commit, with the
  inbox's idle, queued, stale and request-ID rules; entries carry the
  task's `byTaskId`. After the invocation ends or its abort mark is
  published, every operation raises `InvocationEnded`. Inputs, waits and
  the subagent tool follow in DE31b–h; defaults are unchanged.
- Conversation tree on durable stores (DE30e).
  `conversation_tree.tree(session, conversation_id, limit)` reads, in one
  read on the Session line, a conversation's path to its root, one page of
  its forks with their fork entries and ownership, and for each branch
  where its model context runs (the newest visible head marker, the entry
  it starts at, the newest visible entry). `children(...)` continues the
  page with a cursor; `atree` and `achildren` read from a task. The durable
  product session, RPC and TUI still refuse tree.
- Reset races on durable stores (DE30d). A reset admitted while the
  conversation is idle but holds items a failed run kept now places them
  at once, as Pi does: the kept writes land, the reset follows, and a kept
  follow-up starts its run in the new context. A reset while a run waits
  for its after-run tasks queues until they end. A compaction of a fork may
  cut at an inherited parent entry. `conversation_reset.reset` and `areset`
  take `queue_modes`; `reset` refuses a call from a running event loop.
  The durable product session is unchanged.
- Context at a fork entry on durable stores (DE30c). A fork's first
  provider request is its parent's context at the fork entry plus its own
  input, through forks of forks; parent resets after the fork point stay in
  the parent and a fork's reset cuts inherited history for the fork only.
  A numeric head write in a fork may now start at an inherited input
  instead of being refused. The durable product session is unchanged.
- Aborts and owned children for a task's conversation handles (DE31c2).
  A task's commit creates a conversation it owns
  (`TaskTx.create_conversation()`, which copies the owner conversation's
  agent on a harness Session) and lists them (`scan_conversations`); the
  commit that ends the task refuses a new one. `handle.abort()` marks the
  conversation's live work (`background=True`: its background work too),
  withdraws its queued inputs and waits while the task's owned drain runs
  the cleanup; outside the task's owned subtree it refuses
  `not_supported` unless nothing is live. `submission.abort()` withdraws a
  queued submission (`aborted`, `already_placed`, `settled`). Generations
  and tool tasks in a task-owned conversation now accept an abort mark
  their owner set. Defaults are unchanged.
- Awaited child work for a task's conversation handle (DE31c1). A bound
  submission's `wait()` returns its settled record and the handle's
  `wait_for_idle()` returns once the conversation's foreground work is
  done; while a task waits for a conversation it owns, its owned drain
  runs that work (the child's runs, their successors and retries, its tool
  rounds and `afterRun` tasks). A wait
  elsewhere refuses `not_supported` unless already satisfied. Runs outside
  the product conversation settle their inputs at their end and start the
  next run from the conversation's agent; a generation in a task-owned
  conversation is no longer refused, and an owner's abort cascade signals
  a child run on the drain. Under the product's recovery catalog a child
  run still faults at prepare (DE31e). Defaults are unchanged.
- Inputs and continues through a task's conversation handle (DE31b). A
  handle admits Pi `input` drafts (`content` text, optional `entry`,
  `whenBusy` steer/followUp/reject, `whenIdle: reject`, `requestId`) and
  `continue` drafts with Pi's admission rules: a busy conversation queues
  input as a steer or follow-up and refuses a rejecting input or a continue
  (`busy`); an idle one refuses `whenIdle: reject` (`idle`) and otherwise
  starts a run. The product conversation admits through the product's own
  shared admission; any other conversation starts a generation seeded from
  its agent's model (`not_supported` without one). Entries a task commit
  places carry its `byTaskId`. Defaults are unchanged.
- Harness conversation creation on durable stores (DE30b).
  `conversations.Conversations(session)` gives a Session Pi 1.5's
  creation hook: every commit that creates or forks a conversation also
  writes its inbox, usage, provider identity (a fresh session ID, also for
  a fork) and agent (empty, the owner's copy for a task-owned conversation,
  the fork's as-of copy), then runs the host's `conversation_created`.
  `root()` keeps Pi's root conversation at ID 1; `create_conversation` and
  a handle's `fork` apply an agent change and an `init` callback in the
  same commit. The `Conversation` handle commits, reads context and entry
  pages, forks and resets, with async spellings, including
  `conversation_reset.areset`. The durable product session is unchanged.
- Pi 1.5 comparison of durable watches and views (DE28f):
  `scripts/durable_reference/cases/watches-views.mts` captures a document
  observer, a folded document watch, a windowed conversation view and the
  task graph on Pi's Memory and SQLite storage, and native gives the same
  calls and ends on Memory, SQLite and a reopened SQLite file (no `pi.live`
  mount and native's usage `settlements` declared). The DE09 completed
  projection is checked against a conversation watch for the end reasons
  they share.
- Public conversation reset on durable stores (DE30a).
  `conversation_reset.reset(session, conversation_id, handoff=None)`
  admits Pi 1.5's `pi.reset` write: an idle conversation starts a new
  context at once (empty, or opened by the handoff text); a busy one queues
  the reset, which ends the run `unanswered`/`reset` after a tool round or
  lands after the answer, with queued follow-ups running in the new context.
  A request ID makes a retry after a crash return the stored reset. The
  inbox now accepts exactly that `pi.reset` shape as a write; the durable
  product session, RPC and TUI still refuse reset. The DE30 work orders
  split forks, context at an entry, reset races, the conversation tree and
  the product surface into DE30a–f.
- Durable task graph view (DE28e), as Pi 1.5.0 `observeTaskGraph` and
  `watchTaskGraph`: `TaskScheduler.observe_task_graph(observer)`,
  `aobserve_task_graph`, `watch_task_graph()` and `awatch_task_graph` show
  every live task as a node (kind, conversation, owner task, `background`,
  `abortRequested`, Pi's state without payloads, owned conversations in ID
  order, and `blocked` when no definition can take it). One mount advances
  at each stored commit that changes a node, in the same publication as the
  conversation views; a registry change, `install_definition`/
  `remove_definition` or a failed migration refreshes `blocked` without a
  commit. Close ends an observer `failed`, a watch `ended`.
- Extension and MCP tools in the durable hosts (DE24e2c). `pipy durable
  start`, a profiled `resume`, `pipy durable tui` and `pipy durable rpc`
  activate the workspace's extensions and start its MCP servers as an
  ordinary session does, and bind their tools in the store's tool catalog
  (MCP exposures as for `mcp_tool`, so `codemode` tools only for other
  tools). A server that redeclares a tool refuses a fresh run on reopen,
  and an interrupted MCP or extension call settles `interrupted`. Only the
  extensions' tools are used; `--no-tools` loads neither.
- Durable registry tools under product sessions (DE24e2b). A product
  session created or opened with an agent source adds the registry's
  executable tools (for example `mcp_tool` and `extension_tool`) to the
  tool catalog it binds, so the model is offered them, a changed
  declaration or revision refuses a fresh run, and recovery after a crash
  replays only an unchanged `safe` tool. Sessions without an agent source
  are unchanged. A Pi 1.5 comparison covers who may call a tool, the
  structured output a calling tool gets and TypeBox-shaped arguments.
- MCP and extension tools as durable registry tools and per-tool output
  limits (DE24e2a). `tool_adapters.mcp_tool(port, exposure)` and
  `extension_tool(registered, port)` map an MCP or extension tool port onto
  a registry tool: `direct` is callable by the model and other tools,
  `model-only` by the model, `codemode` by tools only (`callers:
  ("tools",)`), `deferred` is a deferred tool, and `hidden` gives no tool.
  Their implementation is `mcp.<server>.<tool>` or
  `extension.<extension>.<tool>`, their revision a digest of the declaration
  (description, input and output schema), and they replay only when the host
  passes `replay="safe"`. `ToolRegistration(..., output_limits=OutputLimits(
  max_bytes, max_lines, retain))` lowers the bound of what the model and a
  calling tool read of a result (`retain="head"` keeps the beginning); the
  limits are stored with the result, which keeps its full text. Tools
  without limits store what they did before.

- Durable tool tasks resolve calls through the agent (DE24e1), as Pi 1.5.0
  `resolveTool`: on a scheduler with an agent source a model-issued call
  resolves among the agent's offered tools and a nested call among its
  `callable` tools (`callers`, enabled `tools`); a tool not listed settles
  `tool_unavailable`. A registry tool built with
  `tool_resolution.executable_tool(ToolRegistration(...))` runs itself, so
  extension and MCP tool ports run durably without a construction-time
  registration; `execute` recovery resolves again and ends `interrupted`
  when the tool is gone or its revision changed. `nested_tools.tools()`
  lists the callable tools, and `beforeTool`/`afterTool` of a nested call
  see `parent` (`ToolHookParent`). Schedulers without an agent source are
  unchanged.

- Durable conversation watches and the client transcript (DE28d), as Pi
  1.5.0 `conversation.watch` and `ConversationTranscript`:
  `Session.watch_conversation(conversation_id, window=...)` and
  `awatch_conversation` return a `ConversationWatch` (the document watch's
  `value`, `start`, `stop`, `end`) over the conversation's view mount: one
  listener call at a time, commits made meanwhile folded, past 10,000
  operations one root replacement by the newest window; it ends `ended` at
  close. `ConversationTranscript(loader)` merges every view value into the
  client's whole transcript (`items`: entries, `TranscriptGap`s where a
  window did not continue it, `EARLIER` first), `load_earlier()` and
  `fill_gap()` load pages through the loader (`entry_loader(session, id)`
  for a Session) with concurrent calls sharing one load, and `resume` is the
  window that continues it after a drop or a reconnect. A document or
  conversation watch whose acquisition races a close beginning on another
  thread now ends with that close instead of never ending.

- Durable conversation views (DE28c), as Pi 1.5.0 `observeConversation`:
  `Session.observe_conversation(conversation_id, observer, window=...)` and
  `aobserve_conversation` attach an observer to the conversation's view, a
  `ConversationView` with the `conversation` record, a window of `entries`
  over the fork-aware transcript (`ConversationWindow`: the newest `min`,
  appends up to `max`, then one splice back down to `min`; `from_` to
  resume), `before` and the built-in `docs`. The Session keeps one mount per
  conversation, shared by its observers and dropped with the last; each
  commit that appends entries or changes a mounted document, a deferred one
  when memory adopts it, gives every observer one call whose operations
  rebuild its next revision. Observers end `failed` at close or failure and
  `listener_error` for a fault.

- Durable document watches (DE28b), as Pi 1.5.0 `watchDoc`:
  `Session.watch_doc(token, ...)`/`awatch_doc` return a `Watch` with the
  committed `value`, `start(listener)`, `stop()`, `end`, `wait_closed()`
  and `await_closed()`, or `None` when the document is absent. One listener
  call runs at a time, never inline; commits made before `start()` or while
  a call runs arrive folded in the next call (Chord `PendingOps`: sets of
  one field fold, appends join, past 10,000 operations one root
  replacement), a retirement with the last value. A watch ends `stopped`,
  `aborted` (its `cancel` view), `ended` at close or after delivering its
  task document's task end, `failed` with the Session's failure, or
  `listener_error`. `TaskRuntime.watch_doc` gives a task's phase the same
  watch, stopped when its invocation ends.

- Durable document observers (DE28a), as Pi 1.5.0 `observeDoc`:
  `Session.observe_doc(token, observer, ...)` and `aobserve_doc` attach an
  observer (`advance(call, context)`, `end(end)`) to a document address on
  the Session line and return its committed `value` and `detach()`, or
  `None` when the document is absent. The observer gets each later change
  as `WatchValue(value, ops, retired)`: stored commits at their
  publication, before host commit observers, and deferred commits when
  memory adopts them, before they are stored. It follows its address
  through retirement and recreation, ends `ended` after the commit that
  ends its task document's task, `failed` at close or when the Session
  fails, and `listener_error` when it raises. The observed document stays
  in the document cache while attached. The DE28 work orders split
  watches, conversation views, the client transcript and the task graph
  into DE28b–f.

- Durable overflow compaction (DE29f2), as Pi 1.5.0: an answer that fails
  with a context overflow, when compaction is enabled for the request's
  model and something can be compacted, is appended as an attempt entry and
  the generation waits for a `pi.compaction` (reason `overflow`) it owns;
  after the summary it retries the same attempt, keeping its retry budget,
  without the error entry. A second overflow, a disabled policy, nothing to
  compact, and a compaction that declines, fails or is aborted fail the run
  `model_error` with the overflow text. Silent overflow and a `length` stop
  stay ordinary answers. See `docs/durable-compaction.md`.

- Durable blocking threshold compaction (DE29f1), as Pi 1.5.0: above
  `contextWindow - reserveTokens` with something to compact, generation
  preparation appends nothing, creates a `pi.compaction` the generation owns
  and waits for it; the compaction appends its summary directly and the
  request is sent once afterwards (also after a decline or when nothing was
  found). A failed, faulted, orphaned or directly aborted compaction fails
  the run with `model_error` before any request. A generation that compacted
  starts no other threshold compaction. Esc while it waits is still refused
  (no conversation abort of a generation yet). See
  `docs/durable-compaction.md`.

- Durable background threshold compaction (DE29e), as Pi 1.5.0: when a
  `pi.compaction` definition is registered on the scheduler, generation
  preparation estimates the context and, above `contextWindow -
  reserveTokens - backgroundTokens` (per-model `modelOverrides` apply) with
  something to compact, starts a conversation-owned background compaction
  with reason `threshold` in the commit that ends preparation, unless one is
  listed then. The run does not wait for it; idle waits and a conversation
  abort ignore it, an abort with `background` or of the task stops it.
  Nothing changes without a registered definition. See
  `docs/durable-compaction.md`.

- Durable compaction core (DE29a), as Pi 1.5.0: pure range selection,
  the pi-ai 1.5 token estimate, the per-model `compaction` policy with
  `modelOverrides`, the summarized messages and serialized summarization
  prompt, the context estimate and the `pi.compaction` summary entry
  (`native/durable/compaction.py`). Nothing calls it yet: durable sessions
  still refuse compaction and the ordinary loop is unchanged. See
  `docs/durable-compaction.md` and the DE29 work orders.

- Durable compaction outcomes and recovery (DE29d), as Pi 1.5.0: the
  `beforeCompact` hooks of the scheduler's agent are asked before the
  request (the first decision wins; a decline completes without a summary,
  a summary is placed without a request; a throw or an invalid value is
  reported and skipped). A retryable summarizer error is retried with the
  pinned request after a durable backoff from the host `retry` setting,
  shown as `retry` in the `pipy.live` status. A compaction cut off
  `restartLimit` times fails `restart_limit` (U01), and one the scheduler
  faults or orphans records `compactionFailure`. See
  `docs/durable-compaction.md`.

- Durable compaction while the conversation is busy (DE29c), as Pi 1.5.0
  placement through `admitSubmission`: a summary ready while a run is busy
  (also while it waits for after-run tasks) queues in `pi.inbox` and the
  next `postTools` or `final` boundary places it with the other queued
  writes in ID order; one whose head is behind a further summary or a
  queued reset settles `stale`. An idle summary behind items a failed run
  kept places them and starts their run in the same commit
  (`define_compaction(queue_modes=...)`). Conversation abort aborts a
  summarizing compaction and keeps a queued summary. The completed
  projection treats a placed summary as context. Product sessions still
  refuse compaction. See `docs/durable-compaction.md`.

- Durable manual compaction when idle (DE29b), as Pi 1.5.0
  `Conversation.compact`: `compaction_task.compact(session, definition,
  conversation_id, instructions)` admits a `pi.compaction` task
  (`define_compaction(...)`, the generation's construction inputs) and its
  `pipy.live` `compactions` status in one commit. The task pins its
  summarization request, sends it once without tools or caching under the
  conversation's provider session ID, and in one commit records the spend
  in `pi.usage` and places the summary through the write submission
  `compaction:<taskId>`, or fails `no_model`/`model_error` into
  `compactionFailure`. A crash before that commit resends the pinned
  request once; after it nothing is sent again. Durable product sessions
  still refuse compaction. See `docs/durable-compaction.md`.

- Durable nested abandonment (DE25d), as Pi 1.5.0: the nested calls of a
  tool that is not replay-safe are created with `abandonOnRestart`, so a
  reopened scheduler marks them `abortReason: "restart"` before they run
  again. A nested call that ends without a result of its own now leaves its
  caller one (`aborted`, `interrupted` or `abandoned`, with the details it
  reported). A caller with an abort mark ends its running nested calls
  instead of leaving them `running`; `nested_tools.execute(...,
  signal=event)` stops only the wait (`NestedWaitCancelled`) and the key
  returns the call's result later. Inspection no longer reports a caller
  that owns nested calls, or a live unmarked nested call, as `incompatible`
  (a product resume called such a run held), and a held caller owning ended
  nested calls can be adjudicated or retried.

- Durable `onYield` hooks run (DE25c2): the first `{"continue": text}` of
  a final answer's hooks appends the text as a user message and the run
  goes on with the next request, unless a steer, follow-up or reset is
  queued; no `afterRun` is asked for that answer and `maxTurns` counts
  again from the continuation. A durable product run held for its
  `afterRun` tasks now also holds when an operator retry was handed the
  run, ends without a run failure when its generation faults, and stays
  busy for admission. `resume()` no longer reports `held` for a task whose
  abort is under way.

- Durable product sessions take an agent source (DE25c1):
  `create_durable_product_session`, `open_durable_product_session` and the
  sync variants accept `agent=AgentSource(...)`, which is never stored. The
  conversation's agent then shapes the prompt and offers its tools, limited
  to the tools the store's catalog saved (a registry tool outside the
  catalog is not offered; after a narrowed recovery only what the current
  catalog still supports). `maxTurns` ends a product run `turn_limit`. An
  answer, or a round whose every result terminates, whose agent selects
  `afterRun` settles the run's inputs `done` at once and keeps the run
  active until the hooks' tasks end; queued items are placed only then,
  also after a reopen. The agent's `pi.system` entries project no message
  in `completed()`.

- Durable kept contexts and read budgets (DE27f), as Pi 1.5.0:
  `TaskRuntime.context(conversation_id, at=None)` reads a conversation's
  committed context and keeps its range per conversation, so a later read
  by any task with the same head marker scans only the entries committed
  since. A conversation keeps it while busy and for
  `context_retention_ms` once idle (`TaskScheduler(...,
  context_retention_ms=...)`, milliseconds or a getter, else the agent
  settings, default ten minutes; `0` drops it once idle). New budget tests
  port Pi's storage-benchmark reads (replay tails, historical reads around
  a newer base, fork depth) and a long-tail context read.
- Durable document cache retention (DE27e), as Pi 1.5.0: a Session's
  cached documents leave memory once unused for `document_retention_ms`
  (a number of milliseconds or a getter read at every use; default ten
  minutes, `math.inf` keeps them) and load again from Storage with the
  same value, continuing the stored deltas and bases and migrating again.
  Documents with held changes or an attached observer, and documents a
  running transaction holds, never leave; eviction runs on the Session line
  and writes nothing.

- Durable document history invariants (DE27d): new tests pin, through real
  Session commits on Memory and SQLite, that Storage at a commit, the
  Session's as-of read of the commit's entry and its current snapshot agree
  under every checkpoint policy and version transition; that a version base
  is written even for a migration that changes no value and never asks
  `checkpoint_when`; that a failing migration fails only the call; and that
  documents of unknown kinds or newer versions keep their stored value
  through retirement, migration and forks. Behaviour is unchanged.

- Durable conversation forks (DE27c): `tx.fork_conversation(parent, at,
  ownership)` creates a child conversation at a visible entry, as Pi 1.5.0
  `forkConversation` does. The child gets a definition-free `document.copy`
  of every `asOf` document alive at the entry's commit in the conversation
  that owns the entry and of every `current` document of the parent, keeping
  the stored value and version of unknown kinds and versions; `initial`
  documents start fresh. Commit observers see a `DocumentCopied` change per
  copy. Typed access to a copy in the same transaction turns it into a
  creation of the (migrated) value; the transaction may not change a copied
  source or a `current` document of the parent.

- Durable historical document reads (DE27b): `Session.snapshot_as_of()`
  and `asnapshot_as_of()` read a rewindable conversation document as of an
  entry, as Pi 1.5.0 `snapshotAsOf` does. The entry may come from fork
  ancestry; the read takes the incarnation alive at the entry's commit in
  the conversation that owns the entry, replays it in Storage and migrates
  an older version in memory. Nothing is cached, stored or created: an
  absent document reads `None`. An entry not visible from the conversation
  is refused; a `latest` document fails only the call with Storage's
  historical-content refusal.

- Durable document history and copy in Storage (DE27a): Memory and SQLite
  read a document at a commit seq as Pi 1.5.0 does. A rewindable
  conversation document replays its newest base at or below the point and
  the deltas up to it, also after its retirement; session, task and
  `latest` documents refuse historical content, while their records are
  still found and scanned alive at a point. A `document.copy` write creates
  a conversation document from its source's stored value and version,
  resolved against the batches before it; a source the batch changes, an
  unreadable or mismatched source refuses the batch. Before, both refused
  the whole commit call as unsupported. No store format change.

- Durable tool rounds (DE25a): every call of a model's tool round gets a
  `pi.tool` task in call order. A call to a tool the request did not offer
  settles `Tool <name> is not available` in its own task, through
  `afterTool`, as Pi 1.5.0 does; before, the generation wrote that result
  itself and no hook saw it. A round is sequential when the host setting
  `tool_execution` is `"sequential"` or an offered call's agent tool
  declares `execution_mode="sequential"`: its calls start one at a time,
  and an abort writes `aborted` (or `tool_unavailable`) results for calls
  that never started. Tools declaring sequential mode are no longer held
  `incompatible`. `pi.tool` is now version 3; stored version 2 tasks
  migrate unchanged, and an older pipy refuses a store after that
  migration.

- `pipy durable rpc` answers `bash` and `abort_bash` (DE43f) as
  `pipy repl --mode rpc` does and records each execution as a display-only
  `bashExecution` entry through the host commit before answering, so a
  reopened mode shows it: `get_messages` lists it at its place, the durable
  TUI draws it as a restored `!` command, and the SDKs and the viewer return
  it under `completed().displays`. The model does not see it. A host's
  display-only entry may now precede the conversation's first input, as Pi
  1.5 allows; before, it refused `no_input`. An older pipy refuses to open
  a store holding such an entry (for example a `bash` run before the first
  `prompt`).
- One durable store can be handed between `pipy durable tui`,
  `pipy durable rpc` and the synchronous SDK in either order (DE43g): a
  mode killed in a tool call leaves its run to the next one, which settles
  the cut call once as an uncertain result and continues without repeating
  a tool effect.
- Durable host commit (DE43e, opt-in): `commit(callback)` on the async
  durable product session and on `DurableSyncSession` runs the callback in
  one commit, like Pi's `harness.commit`. Its `DurableHostTransaction`
  admits an input or a continue (the same busy, idle and request-ID rules
  as `submit`), writes `host.<name>` conversation documents and appends
  display-only entries; all of it is stored together or not at all, also
  across a crash on either side of the commit. The run still needs
  `resume()`. `pipy durable rpc` does not expose it.
- Durable round settlement (DE25b1): a tool round now settles in call
  order as Pi 1.5.0 does. Only a round whose every result sets
  `terminate=True` ends the run, with the round's answer and without
  another request (an agent selecting `afterRun` holds it with reason
  `terminate`); a terminate result no longer holds the calls after it.
  The agent's `maxTurns` now ends the run after the tool round that
  reaches it (`turn_limit`, under `afterFailedRun`). The generation no
  longer stops in the `blocked` phase on a terminate result.

- Durable round controls (DE25b2): a tool result may set `add_tools` (load
  tools for the conversation's agent) and `handoff` (start a new context
  with that text as its user message and continue the run there), as Pi
  1.5.0's `ToolControl` does. They apply in call order when the round
  settles; the last handoff wins and is written as a `pi.reset` entry.
  The ordinary loop ignores both.

- `pipy durable rpc` (DE43b, opt-in): serves the ordinary `--mode rpc`
  framing over one durable SQLite store. `prompt` admits with a string
  request `id` as its request ID and answers once the admission committed; agent
  events come only from committed facts and carry a stable `durableKey`, so
  a reconnecting client skips what it has; `get_state`, `get_messages`,
  `get_last_assistant_text`, `get_session_stats` and `get_commands` read the
  committed view; other commands answer `unsupported`. Startup resumes an
  unfinished run once, so a killed RPC process hands its run to the next
  one without a repeated tool effect. `pipy repl --mode rpc` is unchanged.
- Read-only durable viewer (DE43d, opt-in): `open_durable_viewer` in
  `pipy_harness.sdk` reads an existing durable store beside its live writer
  without taking the store lease: the committed view and task metadata from
  one committed state each, and change detection by polling. It never
  writes, recovers or resumes; write and execution calls refuse `read_only`
  before storage.
- `pipy durable rpc` busy controls (DE43c): `steer`, `follow_up`, `abort`,
  `abort_retry`, `compact` and the model, thinking, queue-mode and auto
  settings report the durable product's `incompatible` refusal, as both
  durable SDKs do, while a run executes and while idle; they wait for busy
  inbox admission, the public abort, a configuration document and durable
  compaction.
- Migrated native sessions take input (DE41 seeding): the first prompt on
  an activated store, through `pipy durable tui` or the async and sync
  durable SDKs, runs on the imported session history. The provider request
  is the one the ordinary loop sends for the same tree (compaction summary,
  system messages, tool calls and results, signatures and images included);
  a history that cannot be represented exactly is refused with a named
  reason and nothing is written. The first prompt is the first durable
  write, after which reverse migration exports the store's writes (below).
- DE41 reverse export (private Python API): `reverse_migration` on a
  migrated store that took prompts writes the frozen tree followed by one
  native message record per new durable entry (ID `durable-<entry ID>`)
  over the tree in one synced rename, then selects the tree. The export is
  proven first: every record reads back unchanged and the ordinary loop's
  next request equals the store's. Live tasks, queued input, head markers,
  edits, application entries, host documents and nested conversations
  refuse with a named reason; a process death before the new routing record leaves the store
  selected, and the next rollback exports again, including later writes.
- Synchronous durable SDK (DE43a, opt-in): `create_durable_sync_session` and
  `open_durable_sync_session` in `pipy_harness.sdk` drive a durable SQLite
  store with blocking calls (submit, resume, status, inspection, the
  committed view, close). They run the async durable product session on a
  private loop thread, so one store passes between the async SDK, the
  headless CLI, `pipy durable tui` and this facade, also after a killed
  process. `create_product_session` is unchanged.
- Durable scheduler: a failed task migration is reported to the agent
  source's report sink as `MigrationFailed`, once per task and definition,
  before the commit that tried it, as Pi 1.5.0 reports `migration_failed`.
  This covers a throwing `migrate` and a newer definition without one, in
  reservation and abort. A paired Pi case compares the reports and their
  order among commits on Memory and SQLite with reopen.

- `pipy durable tui` (DE42, opt-in): drives one durable SQLite store from
  the ordinary terminal UI. The transcript comes from committed facts only;
  reopen resumes an unfinished run once (an interrupted unsafe tool call
  settles as one uncertain result under its call) and the next prompt starts
  a new run in the same conversation. EOF, `/quit` or Ctrl+C disconnect and
  release the store. Abort, queued input, commands, compaction and streamed
  partials are not available yet. The default `pipy` command is unchanged.
- `pipy durable tui` reopen with an authorized operator retry (DE19c): the
  TUI names the waiting retry's task for `pipy durable resume --task ...
  --resolution-nonce ...` and takes no input until it ran; it no longer
  shows a bare `selection_required` refusal. PTY tests cover a retry of A
  after B and a kill at a stored stream partial (DE42 step 5), and the DE42
  coverage row now records this bounded native evidence (`IN_PROGRESS`).
- DE42 transcript feed: a durable product
  session's committed baseline and later snapshots are drawn on the ordinary
  TUI transcript through the committed event projection, the ordinary
  reducer and the TUI renderer. Each committed row appears once, also after
  reopen; painting commits nothing, and a shape the projection refuses shows
  one notice instead of a guessed attribution.

- DE41 staging (private Python API, no user entry point): a native JSONL
  session can be copied, strictly validated and byte for byte, into a new
  durable SQLite store bound to its final path. The legacy session stays the
  only writer; product open refuses a staged store (`staged_import`).
- DE41 validation (private Python API): a staged store is checked against
  its source under the writer fence, byte for byte, entry by entry and on
  every branch, including both native context projections. Building a
  native session branch is now linear in its depth.
- DE41 activation (private Python API): one routing record per session
  selects the single writable store. After activation every native writer
  of the session refuses (`SessionMigrated`), and the selected durable store
  opens (input on it arrived with the DE41 seeding entry above).
- DE41 guarded reverse migration (private Python API): while the migrated
  store has committed nothing since activation and the frozen tree is
  unchanged, the next routing record generation selects the native tree
  again; it then admits only writers of that exact file, and that file can
  be deleted again through the normal delete path.
- DE41 follow-ups: an owner-inaccessible `routes/` directory is repaired
  before durable product create/open list it instead of refusing with
  `recovery_required`, and reverse migration no longer refuses because of a
  traversal-only ancestor directory.
- Native session writer lock files are owner-readable and -writable even
  when they were created under a restrictive umask.
- A durable scheduler built with an agent source runs the registry's
  extension tasks and follows its reloads (DE23a). A task whose extension
  is missing waits and runs once it is installed. A running phase keeps
  the code it started with; after its progress commit the task hands over
  to a replacement (a newer one migrates first), or keeps running on the
  old code when the replacement cannot take it, reported once as
  `TaskOutdated`. A failed migration is retried only for a new definition,
  and old code is released once the run that used it has ended.
  [Reload](docs/durable-reload.md)

- Durable tool results check their structured output against the tool's
  `output_schema` after the `afterTool` hooks (DE24d): a model-issued call
  loses a value that breaks the contract and the host is told, a nested
  call gets an error result with an `invalid_structured_output`
  diagnostic, and a nested call of a tool without a schema gets its output
  text as the value. Text beyond the output bound, also text a hook
  returned, now reaches the model bounded. The ordinary agent loop does not
  check structured output. [Tools](docs/durable-tools.md#structured-output-and-bounded-text-de24d)

- Durable nested tool calls across a restart (DE24c): a caller that cannot
  run again abandons its unfinished nested calls instead of being held, a
  caller that settles ends the nested calls its rerun did not make again,
  and a crash counts the caller and its nested calls, so at the restart
  limit the model sees the caller's own `restart_limit` result.
  [Tools](docs/durable-tools.md#nested-calls-across-a-restart-de24c)

- A running durable tool can call other tools (DE24b): its
  `context.nested_tools` admits each call as its own keyed `pi.tool` task
  owned by the caller, and the result goes to the caller, not into the
  transcript. A replay-safe caller that reruns after a crash gets the
  results its earlier attempt's calls stored, and a key reused for another
  tool or other arguments is refused before anything runs.
  [Tools](docs/durable-tools.md#nested-keyed-calls-de24b)

- A durable tool result the Harness writes itself (`invalid_arguments`,
  `blocked`, `interrupted`, `restart_limit`) no longer keeps structured
  content an `afterTool` hook added, as in Pi 1.5 (DE24a). Execute recovery
  is pinned to the stored final arguments: it never repairs them or runs
  `beforeTool` again. [Tools](docs/durable-tools.md#final-argument-checkpoint-de24a)

- Durable tool tasks take their `beforeTool`/`afterTool` hooks from the
  scheduler's agent source (`TaskScheduler(..., agent=...)`, DE23b) instead
  of recognising the exact generation definition, so a host may wrap a
  generation's phases again. A generation reads the scheduler's source too
  (`define_generation(agent=True)`; on a scheduler without one it faults
  before any request), and `define_tool_task` no longer takes an `agent`.
  Each phase's registry snapshot is taken as the phase starts, so a reload
  during a phase applies from the next one.
- Durable document tokens take a `migrate(value, from_version)` callback
  (`define_doc`, `define_doc_family`; DE23c). An older stored version is
  migrated in memory when it is first read, and the first commit that
  acquires it stores a base at the new version (also before a retirement,
  without asking `checkpoint_when`); commit observers get that base whole.
  Without `migrate` an older version is still refused. Access with another
  version while the document has held deferred changes is refused until
  `unload_documents()` stores them. [Reload](docs/durable-reload.md)

- An operator retry of a durable run keeps that run (DE19c). It can be
  authorized after later inputs ran, its request stops at the retried run's
  committed boundary (later inputs never enter it), the retried inputs keep
  their receipts and the retry's outcome is recorded as an attempt on the run.
  Sessions with tools now admit their next input, after an answer, after a
  failed run and behind items a failed run or a continue kept. The
  completed snapshot lists each generation's run, and the event projection
  attributes a retry's events to its run. Opening a store with older retries
  links them to the initial run.
- Durable extension hooks compose as in Pi 1.5 (DE22a): the selected
  extensions' handlers run in extension order, a throwing one is reported
  with its extension and the next runs, and cancellation propagates. Hooks
  get first-writer memos shared with their task and raw history reads
  (`entry`, `entries`). A hook native has not adapted yet makes the phase
  fault with its name: a generation checks in prepare and again before a
  recovered request or poll (cancelling a remote poll first), a tool task
  in the phases that run hooks (`call`, `execute`). [Hooks and replay](docs/durable-hooks.md)

- Durable tool tasks run `beforeTool` and `afterTool` hooks (DE22b) from
  the scheduler's agent source (DE23b). The first block wins and a
  throwing `beforeTool` blocks; replaced arguments are validated again.
  `afterTool` sees and may replace every result the task writes, including
  invalid-argument, blocked, interrupted and restart-limit results, before
  the receipt is stored; a crash before that commit runs the hooks again.
  Unlike Pi, `afterTool` does not yet run on `tool_unavailable` and abort
  results (open). Hooks are trusted code: a replacement request with
  numbers outside the durable domain is reported and dropped.

- Durable generations run `beforeProviderRequest` hooks (DE22c) before
  every new provider request, including a retried or recovered one; a poll
  of a deferred request runs no transform. A hook may replace the outgoing
  request for that attempt (validated; the saved request and its offered
  tools stay as prepared).

- Durable generations are `pi.generation` version 2, as in Pi 1.5 (DE22d1).
  A stored version 1 generation counts as work for the host wake and
  migrates unchanged when it is next scheduled, its stored frames stay valid, and inspection, tool rounds and
  the completed projection read both versions.

- Durable generations run `afterRun` hooks (DE22d2, Pi 1.5 run-end tasks):
  an answer whose agent selects `afterRun` is stored, then the hooks ask
  for extension tasks, which the generation owns and waits for before it
  completes, so the conversation stays busy until they end. A crash before
  the tasks exist asks the hooks again; afterwards they are never asked
  again. Product sessions (no agent source) and terminate rounds are not
  covered yet.

- Durable runs that end without an answer now settle their inputs and record
  why, as Pi 1.5 does: a failed model response (`model_error`, with its error
  text), an interrupted request, the restart limit, an abort and a fault. A
  private `afterFailedRun` setting keeps, continues or withdraws the inputs
  queued behind a failed run. After a failure the next input is admitted in a
  tool-free session, and it queues behind kept items. Opening a store whose
  run failed before this change settles that run. Aborting a conversation or an owner task
  withdraws the queued inputs in scope and keeps queued writes. The CLI exits 1
  for a run that a queued reset ended without an answer.

- Durable conversations derive their model context from committed entries at
  any visible cutoff (DE20a). The newest head marker, edits, excluded stop
  reasons, call-order tool results, synthesized missing results and the
  leading system baseline follow Pi 1.5.0. A cutoff read equals the context
  of a fork at that entry. An invalid conversation ID or cutoff raises
  `TypeError` without failing the Session. [Context](docs/durable-context.md)

- A standalone durable planner computes the `pi.system` entries that keep
  named system sections and tools in order (DE20b): minimal patches, order
  rewrites, and a complete baseline after a head marker, as in Pi 1.5.0.
  Generation does not write these entries yet.

- Durable generation sends the derived context (DE20c). Resets, compaction
  summaries and edits shape the request. A call cut off before its result
  gets an error result. `pi.system` entries become anchored request system
  messages. A completed round keeps its real results even when another
  entry was committed between the call and its results. A transcript fails
  before the provider is called if it has duplicate call IDs, a result for
  the wrong tool, or system-message tool declarations other than the
  request's authorized tools (a name declared twice in one system message
  included). The DE19b boundary heads and the dropped
  result of a call before the active range now come from this derivation.

- Durable generation checks a request's own seed system messages against its
  authorized tools like transcript system messages (DE21a), so a seed can no
  longer offer a tool that generation would answer with `tool_unavailable`.
  Creating a durable product session refuses a request template whose system
  messages would fail that check (`UnsupportedDurableCapability`); a store
  whose saved template predates the check opens, but refuses input and
  continue with `incompatible` before any write.

- A durable extension registry and per-conversation agent configuration
  (DE21b), as in Pi 1.5.0: ordered install, replacement and uninstall with
  immutable snapshots; refused duplicate and reserved definitions; the
  `pi.agent` document with `configure` and `addTools`; host settings
  resolution; and agent resolution with selected extensions, wrappers,
  enabled and model-offered tools, callers and deferred tools. Tool names are
  checked again on the routing values a snapshot publishes; an extension
  kept across a change keeps the routing captured when it was published.
  [Agent](docs/durable-agent.md)

- A durable generation built with `agent=True` reads the conversation's
  agent at each prepare (DE21c), through the agent source given to its
  `TaskScheduler` (DE23b): the agent's sections and offered tools become
  `pi.system` entries before the request, the request offers exactly those
  tools (never one the task's seed does not authorize), and a configuration
  change after prepare only affects the next request. Tool admission now
  checks a round's children against the round's saved request. The agent
  path keeps a linked operator retry's run cut (DE19c). When the context
  still changes during the last of three section renders, the generation now
  fails with `context_changed` (an operator may retry it) instead of writing
  sections rendered before that change.

- Durable tasks can page their conversation's raw history with
  `runtime.entries(query, limit, cursor)` (DE20d, Pi 1.5 U48). Compaction
  and resets add their own entries but never hide or change earlier ones.

- Compare six more Pi 1.5.0 durable cases on Memory and SQLite with reopen:
  context at every cutoff, registry changes over stored agents, hook order
  and memo replay after host death, blocked definitions and reinstall,
  reload handover with document migration, and deferred progress across
  crash and close. All durable parity criteria stay open.

- Compare two more Pi 1.5.0 durable cases on Memory and SQLite. A parent
  waiting on, or holding its outcome over, a sleeping child keeps the host
  idle across reopen. A sleeper's abort runs at once. Host death while a
  generation sleeps in a retry or waits for its tool charges no attempt.
  All durable parity criteria stay open.

- The durable product session can start a run without a new input:
  `submit_continue()` is admitted only while idle, places inputs an earlier
  run left queued first and adds no entry. A context with nothing to answer,
  including an empty conversation, ends the run `nothing_to_answer` without a
  provider request instead of faulting the generation; the run ends like
  other failed runs, with `runFailure` and `afterFailedRun` applied.
  `submit(..., when_idle="reject")` refuses an idle conversation with `idle`
  before writing. Product submit and an internal admission inside the
  caller's own transaction share one admission path, which must come before
  that commit's first table write and is stored or lost with it.

- The durable Session can defer a progress-only commit, as Pi 1.5 does. It is
  shown at once and stored with the next writing commit that reads the
  document, at a deadline (1 s by default), on unload or at close. A crash
  loses only the unstored window. A deferred commit that reads another held
  document, or writes more than one document, stores at once, together with
  the held changes it builds on.

- Durable generation commits streamed partials as deferred progress, at most
  every 100 ms. After a crash only the stored partial becomes an aborted
  entry. A stream that crashed before its first store leaves none and records
  no usage.

- Pin two DE16/P10 durable limits with tests. A bash writer that closes its
  store guard can still act after host death and takeover, as in Pi 1.5.0.
  A call still running at host death stays interrupted and uncertain with
  one invocation. Aborting an
  owner or conversation keeps queued and passive writes, as in Pi. The DE16
  remainder spec lists every acceptance condition with its evidence.

- Ordinary durable tasks can wait on a subset of their own children with
  `failFast`. A held or terminal failure requests cancellation of the other
  live members. The parent resumes at its saved checkpoint and can read the
  terminal receipts in the requested order, including after SQLite recovery.

- The durable scheduler can abort an ordinary conversation's foreground tasks.
  Callers can include background work present when the abort is admitted.
  Cancelling the wait leaves cleanup running.

- The durable task scheduler can abort an ordinary task by ID, including
  background tasks. A running task can abort a direct child and await its
  terminal receipt. Blocked leaves record the reason they were orphaned.
  A running owner can also join a restart-marked child’s cleanup. The child
  keeps its restart reason through settlement.

- Exercise Pi 1.5 deferred progress and crash cuts with a fake clock, replacement snapshots and the ordinary UI reducer.

- Pin durable round admission, including Pi 1.5 unoffered slots, across rollback, reopen and reversed completion.

- Add durable replay fixtures for pure tool-result transforms and first-writer memo decisions.

- On durable resume, the first scheduling pass marks unfinished tasks saved
  with `abandon_on_restart=True`. Their foreground children drain before
  owner cleanup. A missing or too-old definition, or a newer one without a
  working migration, holds restart cleanup, and an owner waiting on that task
  waits too. Installing a definition that can run the cleanup, or an explicit
  cancellation, releases the hold. Inspection reports the blocking reason.

- Durable generation now counts a request or deferred poll interrupted by host
  death against its retry budget. It keeps the streamed partial as an aborted
  assistant entry and saves the backoff deadline in the same commit. A clean
  close can resend, and an interrupted poll retries the original remote job.

- Durable task phases can arm one-shot timers on the scheduler clock. Abort,
  close and invocation retirement discard late callbacks. Sleeping tasks now
  release their slot and resume from a stored checkpoint at an absolute
  deadline that survives reopen. Hosts can supply `on_wake` to receive the
  next deadline after the Session adopts a commit. If a host alarm fires
  early, resuming offers the outstanding deadline again. Owned cleanup
  started by `abort_owned` can arm timers as well; they stop with that
  cleanup or at close.

- Persistent native JSONL writers hold a shared logical-session lease in
  `~/.local/state/pipy/native-writer-locks/`. An exclusive claim blocks
  writable reopen, fork/import targets and picker mutations for that ID.
  Deleting or replacing a session file that a pipy writer has open is
  refused, and an append after the file was removed outside the fence fails
  with "native session file was removed" instead of recreating it. The
  directory is per user, never a fixed shared path such as `/tmp`;
  `PIPY_NATIVE_WRITER_LOCK_DIR` replaces it. Each writer also holds a shared `flock` on its own session
  file; if that lock cannot be taken, opening, creating, deleting and
  replacing the session fail with a lock error. Without hard links, imports
  use the kernel's no-replace rename and fail where that is missing too. A new
  session file is written under a private name and published the same way, so
  a failed create never removes another process's file. Without either
  operation it is created in place as before, and a foreign rename during a
  failed create's cleanup remains a narrow risk there. The ordinary TUI still uses JSONL.
  [Session tree](docs/session-tree.md#native-writer-lifetime) ·
  [Writer fence](docs/durable-legacy-migration.md#writer-fence)

- The internal durable scheduler can mark an ordinary owner and its live
  foreground descendants in one commit. A running descendant receives its
  abort signal after publication. Cleanup now reaches owned generations and
  tools and runs from children to parents across owned conversations. A
  completing owner keeps its saved outcome, and unrelated ready work can
  take the first free slot while a child is held.

- Durable SQLite reopen now reports `store_guard_held` while a bash
  descendant retains the store guard after host death or clean close. The
  diagnostic prioritizes incomplete calls, includes up to five recent completed
  launches and counts omitted entries within a 4096-byte limit. Shells inherit
  a read-only guard. The host keeps launch records in the separate owner lock. [Recovery guidance](docs/durable-tools.md#closing-a-running-posix-bash-tool-de16i)

- The opt-in durable SDK accepts a `request_id` on its first input. Reusing the
  key after a lost acknowledgement returns the original entry and generation,
  including after reopening the session.
- Durable runs now consume queued inbox items at their round endings. After a
  tool round, queued writes and the selected steers join the run. After an
  ordinary answer, the selected follow-ups and steers start the next run in the
  same commit, and `resume()` runs it too. A reset queued during a tool round
  ends the run unanswered and records the failure. Busy input through the SDK
  is still refused.

- The durable runtime now persists private inbox entries and withdrawals with
  their submission receipts.

- Durable SDK callers can read a submission's status and wait for its stored
  answer or unanswered reason. Cancelling one waiter leaves the run and other
  waiters active. Reopening by ID returns the saved receipt.

- The durable SDK returns a submission ID, replays a conversation's request
  key after reopen and accepts fresh input after an ordinary answer in a tool-free session. The answer
  and all of its run's placed input receipts commit together.

- Closing a durable Session rejects outstanding and queued task waits while
  a previously admitted commit finishes storage and publication. A second
  closer can join the same callback cleanup after the first caller cancels.

- Durable scheduler callers can await a terminal task or an idle foreground
  scope and cancel their own wait while the shared work continues.

- Add a [headless CLI recovery exercise](docs/durable-headless.md#try-a-crash-after-one-tool-effect)
  that shows one interrupted tool effect and the counts after both resumes.

- The durable scheduler rejects a queued transaction from an ordinary run as
  soon as it reaches the Session line after its abort mark. Earlier writes
  survive, and a same-version replacement can supply the next abort handler
  while the old run finishes cleanup.

- Document what can be recovered with `pipy durable`, which work is parked,
  and the next steps toward interactive recovery in the
  [durable execution plan](docs/durable-plan.md).

- A committed event projection skeleton,
  `native/durable/event_projection.py`, turns the durable completed snapshots
  into the agent loop's events (run start, the input, each assistant, tool
  call and closed round, and the run's end) for an event sink, each fact's
  events once and keyed for reconnect. A generation that ended before its
  assistant ends the run of the last input before it; an operator retry's
  second generation in one run, and any later run's generation after an
  earlier run's failed, faulted or aborted one (it may be a retry), is
  refused, not projected; a refusal blocks the conversation's whole
  projection until DE18/DE19's run records. It is not wired
  into any product surface yet.

- The agent loop's turn semantics live in a pure kernel,
  `native/agent/turn.py`: provider-result settlement, per-call tool admission
  and the tool policy's result transform. The loop's behaviour is unchanged.
  A kernel-equivalence test holds the durable generation's own settlement to
  the kernel and names what the durable round still lacks (tool budget,
  unauthorized-tool result, result transform) for DE22/DE25.

- Tool results keep signed text blocks (Pi `textSignature`): a result keeps
  its blocks when they hold an image or a signature, the session file writes
  and reads `textSignature`, durable storage keeps it, and a truncated text
  slice keeps its block's signature. Provider requests still send no
  tool-result signature, and results of unsigned text are unchanged. The
  durable reporting comparison pairs this with Pi's release 1.5.0 (a sixth
  case with an image and a bounded signed text).

- Native tools can omit their output and report progress, as Pi durable tools
  do. A tool returns `RETAINED_OUTPUT` to use the retained window of its live
  output (the last 50 KB or 2000 lines), and `ToolContext` offers
  `retained_output()`, `report_details()` and `report_diagnostic()` in the
  ordinary and the durable executor alike. Omitted details fall back to the
  last reported ones, and reported diagnostics, plus a `truncated` one when the
  window dropped output, follow the output text. A tool that reports nothing
  gets the result it returned; tools now always receive an output sink. The
  durable reporting comparison pairs the omitted output and its truncation
  with Pi's release 1.5.0 (`retained-tool-reporting-v1`, now five cases).
  See [omitted output and reported progress](docs/tool-details.md#omitted-output-and-reported-progress-p16).

- Retarget the native durable execution campaign to literal Pi durable release
  1.5.0 (`f9a26365`). Only the plan changes: runtime behavior, the pinned
  reference runner and its comparison fixtures stay on release 1.4.0 until the
  bridge slices re-pin and port them. The
  [release 1.5 bridge](docs/specs/2026-11-03-durable-release-1.5-bridge.md)
  assigns every upstream change an owner, schedules the removal of restart
  parking and same-task retry, and records that the native Session line stays
  held through storage instead of adopting upstream group commit.

- The durable scheduler can cancel an ordinary root leaf waiting for other
  tasks with `allSettled`. After its run has retired, pause the scheduler,
  mark the leaf and resume to run its abort handler. The tasks it was waiting
  for can still finish independently. [Task runtime](docs/durable-task-runtime.md#cancelling-a-retired-waiting-leaf-de16d)

- Add private active ordinary strict root-leaf cancellation with committed
  cooperative signalling, post-mark runtime fences and real callback/finally
  retirement joining. Same-run repeats preserve one physical completion; existing
  pending abort, version, cutoff, graph and close/lease gates remain. This is not
  a public abort/cascade or Full/parity completion claim. See the
  [DE16c specification](docs/specs/de16c-active-ordinary-leaf-abort.md).

- Add private settlement for already-marked ordinary strict root leaves whose
  definition was removed: an enabled eligible pass below the abort cutoff retires
  the task as `orphaned/missing_task` without a callback or new attempt. Mark
  admission and present-version drift holds remain unchanged. Bounded native
  QA, implementation CODE and one public SQLite pair were accepted on their
  source epochs; Full, fixture CODE and delivery remain separate. See the
  [DE16b specification](docs/specs/de16b-marked-missing-definition.md).

- Add private terminal-only ordinary root-leaf abort execution: paused
  marking, explicitly resumed captured cleanup, real terminal/fault retirement,
  and existing interrupted-attempt accounting. Nonterminal cleanup and wider
  abort/cascade/failFast/timer authority remain refused or deferred. See the
  [DE16a specification](docs/specs/de16a-ordinary-leaf-abort.md) for the supported
  cleanup boundary and source-qualified validation.

- Add bounded private ordinary allSettled waits through TaskRuntime.commit,
  preserving checkpoints and rejecting combined wait/ownership cycles before
  publication. Terminal targets release waits regardless of outcome; generic
  failFast, timers and abort cascade remain deferred. Private native development
  checks and the accepted advisory CODE review are recorded with their source
  epochs in the [DE15c specification](docs/specs/de15c-ordinary-waiting.md).

- Add bounded private ordinary-owned task execution with held completing outcomes
  and bottom-up terminal document retirement. Generic child commit/memo retains
  Session authority; effective foreground ancestor cancellation intent refuses
  further dispatch/writes without inventing abort cascade or completion. General
  failFast waits, active cancellation and public ownership APIs remain deferred.

- Add owned native client identity to provider requests and durable profiles,
  including truthful pipy/Python user agents, release 1.4 attribution and OpenCode
  session routing. Configured headers and request callback deletion retain
  precedence; Codex provider-owned fields remain protected. Request overrides
  persist in canonical V3, with exact identity-free V1/V2 compatibility and
  current host defaults applied only at outbound transport after recovery gates.

- Add a bounded retry-admission reference profile with genuine parked and live
  no-op cases, retaining native Tool-terminal versus Pi generic-running raw
  states at the held callback; no general owned-task or Task-state parity claim.

- Target literal Pi durable release1.4.0. Document definitions now require an
  explicit keyword-only checkpoint callback; existing policies keep their behavior.
  Checkpoint fixtures use a new required-policy profile with unsupported missing
  policy success cases removed. Native client identity is described above; broader Models wrapper parity remains open.

- Preserve completed-watch delivery with eager task factories by registering
  owned capture/consumer tasks before their bodies can finish. Cancellation before
  first execution and factory refusal create no unowned inner coroutine.

- Make same-task Product retry acknowledge reset and admission of an owned
  continuation. Active resume joins it; retry during active same-selection work
  refuses busy. The one-shot retry command waits for its exact result and physical
  close before emitting the reset report plus run result. Post-ACK continuation
  errors use the fixed `continuation_failed` code; close still joins ownership
  and preserves native cleanup-error priority. No new-attempt or receipt authority
  changes, public operation tokens or live restart-policy controls are added.

- Add a private transaction-local ordinary-owned-live query. It captures committed
  ownership before writes and evaluates genuine staged candidates on the same
  synchronous transaction, traversing ended ordinary intermediates while cutting
  background subtrees. Graph validation is separate from commit eligibility;
  existing scheduler and strict orphan admission fences remain unchanged.

- Add private explicit orphaning when a generic pending root leaf has strictly
  newer captured code with no migration handler. Structural eligibility remains
  separate from observed-failure authority; both store the existing
  `migration_failed` outcome. The action invokes no fitting or task callback and
  preserves strict admission, atomic task-document retirement and worker joins.
  Public/general abort remains deferred.

- Add private explicit orphaning after a genuinely observed migration failure for
  the current owner's strictly newer captured definition. The action uses the
  existing atomic terminal/document retirement and lifetime rules without running
  migration or task callbacks. Inspection-only failures and stale owner/binding
  observations refuse; public abort remains deferred.

- Add private explicit orphaning when a generic pending root leaf has a present
  captured definition older than its stored version. The action uses the existing
  strict graph, quiescent admission and atomic task-document retirement rules; it
  performs no fitting or migration. Missing/equal/newer definitions refuse, and
  generic terminal repetition writes nothing. Public abort remains deferred.

- Add private explicit orphaning for a missing-definition generic pending root
  leaf. Complete ownership and incoming-waiter checks precede one atomic terminal
  transition and current task-document retirement. Existing history policies and
  worker/lease joins remain authoritative; repeated terminal calls write nothing.
  Public abort, built-in tasks, cascade and active cancellation remain deferred.

- Add private idle durable-task definition installation and removal. One immutable
  generation keeps captured handlers and inspection support coherent; retained
  source identity preserves migration-failure memory across unchanged reinstall.
  Actual admitted scheduler activity refuses publication. Accepted installation
  can wake an enabled owner, while paused owners remain paused. Publication itself
  performs no migration or durable write. Built-in authority, saved retry winners,
  Product catalogs and active handover remain outside this private control.

- Allow an opened private durable scheduler to publish its restart limit on the
  existing Session line. Reservation and owner inspection capture one
  immutable policy per decision. Publication writes no durable state, resets no
  counters and does not wake or enable work; explicit resume requests a pass.
  Async cancellation joins the accepted job without promising rollback. Product,
  SDK and CLI retain their immutable constructor policy and expose no live setter.

- Add cold reservation-time migration for generic private durable tasks. Newer
  captured definitions can transform detached input/checkpoint atomically with
  reservation; ordinary failure is remembered per owner and does not starve
  later eligible tasks. Owner inspection distinguishes required from failed
  migration without exposing callbacks or payloads. Built-in model/tool migration,
  live registry handover and full recovery parity remain outside this increment.

- Park durable tasks at a default five consecutive restarts without task-state
  progress. Expose the current count, effective host limit and parked status;
  fresh owners can choose a higher limit or Infinity. Public `retry_task` and
  `durable retry-task` reset the same task and admit owned continuation. Saved receipts remain unchanged and can also be parked;
  resetting deliberately discards the current streak, so a subsequently created
  interrupted receipt reports null for the missing observation. All durable CLI
  commands accept `--restart-limit` with documented finite binary64 parsing.
  New-attempt authorization and historical adjudication remain separate. Live
  Product configuration, migration/abort budgets and broader task/ownership parity
  remain deferred.

- Add explicit native historical-tool adjudication through the durable SDK and
  CLI. A validated blocked attempt can commit an uncertain interruption without
  invoking it, or preserve its actual saved receipt. The separate private audit
  supports same-nonce decision recovery, including after settlement or a later
  scheduler fault. Fresh decisions require matching product/profile authority;
  valid winner replay can be profile-free. Opaque or unverifiable evidence stays
  held, retry remains a distinct new attempt, and continuation requires explicit
  resume. The operation does not establish effect absence or whole DE13 parity.

- Continue intact recovered durable tool executes with an explicit uncertain
  interrupted result when safe replay is unavailable. Retain committed output,
  details and diagnostics without invoking the tool again; an existing valid
  receipt remains the first winner. Changed tool catalogs require a closed
  noninvoking resume before scheduler writes, and subsequent requests retain
  only saved, unchanged current capabilities in saved order. Historical blocked
  work and opaque receipts remain held for explicit repair; no automatic blocked
  migration is introduced by that recovery path; restart parking is a separate
  host policy.

- Add retained output, explicit details-prefix acknowledgements and typed
  diagnostics to opt-in durable tool execution. One owned flusher and bounded
  preparation retain physical workers, callbacks and finalizers through close.
  Ordinary tool/reporting failures continue with a fixed error result on the
  actual failed child; commit or ownership failures never become handled errors.
  Intentional tool argument refusals keep their useful message and existing
  completed malformed-arguments outcome. Malformed task result references use
  fixed reader refusals before entry lookup, including missing, non-integer and
  out-of-range entry IDs; completing children keep their safe-skip behavior.
  Request, tool-call and operator-retry admission compare equivalent frozen
  schema arrays consistently while preserving declaration and replay checks.
  Diagnostic/failure facts retain their actual saved receipt internally while
  public output excludes private intent/prepared/workspace/key fields. Normal
  fact/receipt v1 output stays unchanged. New fact2 model text preserves image
  order and newline-bearing empty text blocks. Native signed tool-result blocks
  remain unsupported; historical blocked migration, full metadata/resource parity and all
  whole durable parity obligations remain open. Existing operator-retry tests
  retain real infrastructure uncertainty after an applied effect; invalid final
  results now exercise ordinary handled failure.

- Add normal tool-details presence and finite JSON values across native results,
  canonical storage, SDK/JSONL/CLI output and renderers. Missing, null and
  unchanged transforms are distinct; saved canonical v1 bytes retain their old
  unknown-None interpretation. New rich histories use codec v2 only when needed.
  Finite typed nested evidence preserves scalar/array/null composite details;
  legacy mapping/absent output stays unchanged. Durable run JSON is version 2.
  Normal snapshots retain the existing Python JSON domain, including tuple
  descendants and arbitrary finite integers; durable ingress still requires
  exact finite binary64 values without rounding. Iterative value copies preserve
  deeply nested old v1 messages and exact string/key representations.
  New tool results retain native stdlib JSON encoding admission, preventing
  unsupported producer values from entering history before JSONL persistence
  fails. Extension final/partial forwarding and explicit replacement hooks keep
  their JSON text-copy semantics, including surrogate-pair normalization for
  UTF-8 output. Historical canonical reads and unchanged hook details keep their
  broader value domain and raw string representations.
  This DE13a prerequisite does not enable unsafe interrupted-error continuation;
  retained reporting is a separate addition below. All full parity obligations
  remain open.

- Add opt-in `pipy durable start/resume/inspect/authorize-retry` over the native
  durable SDK, with explicit paths/profile, passive metadata inspection and
  committed rich output/usage. The CLI retains actual acquisition, workers,
  finalizers and path ownership through signals, output cancellation and close.
  Inherited stream flags stay intact and accepted blocking I/O joins off-loop
  before the lease releases. Output preserves any caller-buffered prefix before
  the command payload. Unsupported options refuse before effects.
  Credentials use existing runtime
  authority, with no credential flags. Existing CLI defaults stay unchanged.
  Historical blocked uncertainty remains held pending explicit new-attempt authorization;
  full parity and broader live lifecycle remain later work.

- Add an opt-in async durable Python product session with exact SQLite reopen,
  one atomically accepted input and explicit resume. The same Session and
  scheduler own provider/tool recovery, committed rich snapshots and explicit
  new-attempt retry. Cancellation retains actual workers and path ownership;
  unsupported compaction/tree/queues/extensions refuse before admission.
  Existing synchronous SDK and CLI defaults remain unchanged. This is not full
  durable parity.

- Add private metadata-only durable inspection and explicit operator retry.
  Pure reads never run task/auth/provider/tool code; existing-store inspection
  validates the effective WAL schema without migrating. Retry preserves old
  uncertainty privately and atomically authorizes a new attempt; blocked tasks
  with any receipt remain held even when abort is requested. Invalid operator
  IDs use fixed inspection/resolution errors before reads or path access.
  Actual cleanup retains SQLite ownership.
  The opt-in Python factory is available; CLI activation and full migration/control policies remain later.

- Add private committed completed-message/outcome snapshots with gapfree
  attachment, ordered tool-result prefixes, coalesced async observers and truthful
  drain/reconnect semantics. Listener failures stay isolated; actual read tickets
  retain SQLite ownership through canceled waiters and consumer-loop teardown.
  Observation reuses committed usage and receipts without executing effects.
  Product/CLI activation and full watch/event/partial parity remain later work.

- Add private durable sequential tool execution on actual generation-owned tasks.
  Acknowledged intents retain prepared arguments and explicit replay contracts;
  unsafe recovery blocks later effects, committed receipts survive result-write
  failure, and closed rounds continue with ordered results and fresh requests.
  Actual tool workers/finalizers hold close and SQLite ownership until exit.
  Product/CLI activation and full interrupted-error continuation remain later.

- Add private durable generation with saved request identity/options/pricing,
  committed response reuse and atomic assistant/usage/real owned-tool admission.
  Actual provider worker/finalizer joins remain owned through close. Observation
  is completed-only; DE08 supplies private tool execution, while product/CLI
  activation remains later work.

- Activate private canonical durable checkpoints on real versioned task phases,
  preserving rich requests/outcomes, saved provider semantics and pricing.
  Reconstruction uses live credentials and immutable auth-owned private header/
  target references; malformed data, source drift and callbacks refuse before
  provider effects. Product defaults remain unchanged.
- Forward configured static headers through the native Codex construction path;
  live Codex authentication overwrites Authorization/account headers regardless
  of casing. Internal reconstruction uses the selected colocated Codex auth store
  and binds detached Azure target/API and transport cache defaults.

- Add a private sequential durable task runtime with explicit resume, acknowledged
  reservations, scoped entries/documents and first-writer memos. Interrupted
  running tasks recover once; close joins phase finalizers, preserves the latest
  admitted state and releases SQLite ownership last. Storage failures seal the
  owner. This remains internal; product defaults are unchanged.

- Add private immutable task definitions and real typed durable task creation.
  Creation owns input, preserves initializer mutations on its detached copy,
  validates final JSON before minting and retains atomic Session rollback.
  The private runtime below supplies scheduling and recovery; product defaults
  are unchanged.

- Add private durable document checkpoint policies with exact synchronous bool
  results, immutable persisted candidates, atomic base/count reset, scoped
  callback authority and rollback on policy failure. Explicit document unloading
  uses the existing Session line and cold-loads persisted values and counts;
  retained snapshots remain valid. Product defaults are unchanged.

- Internal durable Session document drafts now use the existing mutation tracker
  and persist actual normalized deltas by default. Empty operation batches retain
  the committed snapshot; structural changes with nonempty operations still write
  even when final values compare equal. Acknowledged adoption keeps the persisted
  value, delta count and immutable published operations together across Memory,
  SQLite and reopen. Creation remains a base; checkpoint policies and explicit unload
  are described above. The owner-selected replayed value also retains native
  signed-zero fidelity. Product defaults are unchanged.

- Add private pure draft mutation provenance and immutable normalized decoded
  operations, with owned replayed values, placement/detachment and revocable
  mapping/list views. Numeric-looking JSON keys remain supported; comparison
  projects only JavaScript array-index own-key order while retaining raw profiles.
  Session/Draft/Tx activation is described above. Checkpoint policies are described above; product defaults are unchanged.

- Internal durable Memory/SQLite storage now applies supplied current document
  deltas atomically, persists actual operations and preserves lossless values
  and committed tail counts. Semantic SQLite schema2 upgrades existing bases
  without rewriting them and makes older openers refuse the new format.
  The default Draft/Tx/publication join is described above; checkpoint policies are described above. Product defaults are unchanged.

- Add private owned decoded JSON operation validation and atomic application for
  future durable deltas, with exact UTF-16/path/array behavior and pinned Node
  comparison. Supplied Storage deltas and the default Draft/Tx join are described
  above; checkpoint policies are described above.

- Add a private bounded streaming line scanner for future durable readers, with
  immutable byte offsets and exact replacement-decoded UTF-8 sizes across arbitrary
  chunks. Filesystem and runtime integration remain in DE32b.


- Add private typed singleton/family document tokens for session, conversation
  and task scopes, with copied first seeds, atomic table/document updates and
  complete terminal-task document retirement. Product defaults are unchanged;
  operation/delta/checkpoint preparation is described above.

- Add a closed internal Pi SQLite/Memory oracle with native reopen checks,
  exact observed divergence witnesses and explicit unused-ID lifetime evidence.
  Compare requires raw Pi reference EXPECTED; native ACTUAL accepts raw or
  already-projected spelling with the same verdict. Missing actual continuations
  remain causal mismatch reports without inventing a Storage call.
  This adds backend validation without changing product defaults or parity status.

- Add a private versioned canonical DTO codec for future durable checkpoints.
  It preserves rich messages, request snapshots, provider/tool outcomes and
  fields excluded from equality, rejects malformed trees and live callbacks,
  and owns all mutable payloads. Actual checkpoint/runtime integration remains
  DE06b; no product defaults or parity requirements close in this slice.

- Validate the internal sync/async Session over real SQLite, including mixed
  table/document commit and reopen, durable acknowledgement loss, real write
  refusals, and ownership release after close failures. Add a bounded native
  current-base SQLite workload with complete persisted readbacks, three write
  shapes and real SIGKILL-WAL recovery. The paired Pi SQLite oracle remains the
  next DE03d2 slice; no product/default behavior or parity completion changes.

- Add raw-base documents to the internal durable SQLite store: create, replace
  and retire commit atomically with table writes, current reads and indexed
  scans match memory, and values and numeric versions retain signed zero and
  large integers across reopening. Current-only revisions are reclaimed while
  rewindable bases remain stored; historical reads, deltas and copies stay
  deferred. Native tests now run every bounded Storage contract across memory,
  SQLite and reopen, plus real write refusals, acknowledgement loss, process
  death before/during/after commit and a concrete page-reuse bound. The paired
  Pi SQLite comparison and every parity requirement remain open.

- Add table storage to the future durable SQLite store (internal; no product,
  default or public API change). Conversations, entries, tasks and submissions
  commit atomically and read back exactly as written, also after the store is
  closed and opened again, with the in-memory store's behaviour where Pi's two
  storage backends differ: the last writer of a request ID wins, descending
  scans include the largest ID, and raw page limits and broken ancestry fail
  exactly as in memory. The in-memory store's own acceptance tests run over
  memory, SQLite and SQLite reopened after every commit. A read that spans
  several statements sees one committed state, every read checks the stored
  record and its indexes, and damage, including a value of the wrong kind for
  its column or stored text that is not valid UTF-8, is reported as storage
  corruption. A process forked while the
  store is open cannot use it and never waits for it. A commit whose outcome
  SQLite cannot report, or a failed rollback, makes that instance refuse
  further use until the store is reopened. Documents and crash cuts are now
  covered by DE03c2 above; every parity requirement remains open.

- Add schema version 1, migrations and open-time integrity checks to the
  future durable SQLite store (internal; no product, default or public API
  change). A new store gets Pi durable's SQLite schema with Pi's table and
  column names, stores its payloads losslessly and names itself in the
  database header (the application ID "PIPY" and its schema version), so
  `open` refuses another application's database, a store written by a newer
  pipy and the remains of an interrupted create without changing a byte of the
  database or its log, usually before SQLite reads the file. Migrations run in
  one transaction under the owner lock: a failing migration rolls back
  completely and can be retried, a crash leaves the previous version, and the
  next `open` migrates again. Every `open` checks the store's exact schema and
  its metadata; after a crash it first validates the store on a read-only
  connection and runs SQLite's `quick_check`, so a damaged store is refused
  with its database and write-ahead log unchanged, and damage SQLite reports
  at any step of opening or closing is raised as the same storage-corruption
  error. An interrupted create is never adopted silently; the storage document
  describes how to remove it and create the store again. Real-process tests
  cut creates and migrations with SIGKILL on macOS and Ubuntu; storage
  semantics and every parity requirement remain open.

- Add private path ownership and a verified connection lifecycle for the
  future durable SQLite store (internal; no product, default or public API
  change). One process owns a store path at a time through an exclusive lock
  on a never-deleted `<name>.lock` file. A second owner, in another process or
  in the same process through a symbolic-link, relative, `..`, case or Unicode
  normalization alias, is refused at once without touching the owned database,
  and hard-linked files and a symbolic-link database name are refused even
  when nobody owns the store. `create` and `open` are explicit: invalid input
  or an `open` of a missing path changes nothing on disk, `create` refuses
  leftover SQLite files and removes the database again if a later step fails,
  and `open` checks the database header before SQLite reads the file, refusing
  anything but a WAL database, or a leftover rollback journal, without
  changing a byte. Contract boundary. The store directory is private to the
  owning user (owned by that user, mode `0700`; missing directories are
  created that way, and keeping an existing one private is the caller's part).
  While any owner holds a store, from the moment an open or create of it
  starts until its close has completed, renaming, replacing, hard-linking or
  deleting any store file (the database, its `-wal`, `-shm` and `-journal`,
  and the lock file), by any actor, is outside the contract. pipy detects some
  of these cases on a best-effort basis (the identity checks under the lock,
  after connecting and after configuration; the parking of descriptors that
  reach a claimed database; the re-check before each unlink of a failed
  create) but guarantees nothing about them. SQLite's own guidance is the
  same: do not rename, unlink or replace an open database or its journal. With
  the store files left in place, the guarantees hold: one owner per store
  across processes and within the process, owner-only file modes, no
  descriptor of a store file held by another owner in this process is ever
  closed by pipy, and invalid input, an `open` of a missing path and a store
  refused before its lock is taken have no filesystem effect. Pi durable 1.3.0
  has no cross-process locking at all, so this remains strictly stronger than
  the reference. Created directories are 0700 and every store file is 0600
  whatever the umask; existing files with group or other bits are tightened,
  and shared or network filesystems are refused. Every SQLite setting is
  explicit and read back (WAL, synchronous FULL with full fsync on macOS,
  in-memory temporary storage, untrusted schema off, and secure delete on
  every platform, so deleted rows are zeroed in the database file), and close
  checkpoints the log, closes the connection and releases the lock even when a
  step fails. A forked child keeps no copy of the lock and never finalizes an
  inherited connection, which would otherwise delete a later owner's
  write-ahead log. Real-process tests cover SIGKILL recovery, umasks, exec and
  fork on macOS and Ubuntu; the schema, storage semantics and every parity
  requirement remain open.

- Add the paired acceptance for the first internal durable Session
  (verification only; no product, default or public API change). Closed
  recipes drive the actual pinned Pi Session and the native Session, in both the
  blocking `commit()` and the asyncio `acommit()` form, over their real
  in-memory backends, and compare outcomes, the ordered storage calls and
  returns, publications, listener and close events and the terminal end for 41
  scenarios: commit atomicity before and after the storage acknowledgement, IDs,
  ingress copies, the table read phase, final owners, raw-base documents
  (identities, placement copies, empty batches, revoked drafts, pending
  acquisitions, assembly rollback, retirement, cold loads), cancellation cuts,
  failure poisoning, publication order and listener containment, and close
  draining. A closed map ties every original DE02/DE02b requirement to paired
  scenarios or native tests. Twenty-four schema-valid trace mutants must
  mismatch, the b2b source mutants are rerun as negative controls, and the
  native recipes run in a bounded child process. Python-only behaviour
  (reentry, task cancellation, affinity, coroutine listeners, rejection timing)
  stays covered by the native suites, and every parity requirement remains open.

- Add the first internal durable Session (private; no product, default or public
  API change). One FIFO mutation line inside the existing lifecycle owner runs
  one transaction at a time through a blocking `commit()` and an asyncio
  `acommit()` that drive the same transaction core; the async form sends each
  storage call to the event loop's default executor and owns no thread. The
  commit order follows Pi: a cancel view is checked only when a queued commit
  gets its turn, a callback that caught a failed read cannot commit, pending
  operations are drained before the line moves on, an adoption failure fails the
  Session and rejects the durable commit, and committed changes are published
  synchronously before the commit returns. Cancelling an `acommit` task while
  its callback runs rolls the commit back; once the callback has settled, the
  commit completes and only the waiter is cancelled. Internal listeners fail the
  Session on a throw while the durable commit still resolves; host commit and
  close listeners are contained and reported. Close seals the line, runs close
  listeners once and closes storage only after accepted work has drained, and a
  failure closes storage only after the running transaction leaves the line.
  Re-entering the Session from its own transaction raises instead of
  deadlocking, also when waiting for close. Handing the line to the next
  transaction is a single step, so no queued waiter can miss its wake-up; a
  second closer never drains while close listeners are still starting; a
  backend close claimed on an event-loop thread runs in the loop's executor;
  and no listener is released while the Session's lock is held. A close
  listener may call `close()` (it returns without waiting, as in Pi). A commit
  never waits for a background storage close; a process-control failure in
  that background close is reported through the event loop's exception
  handler. Deterministic
  sync and async tests over the real in-memory backend cover the pinned Pi
  session and storage-failure cases, and nineteen private negative controls
  must each fail. The paired Pi acceptance (b3) and
  every parity requirement remain open.

- Add a private durable transaction core and raw-base document drafts (internal;
  no commit entrypoint and no product, default or public API change). Each
  transaction operation runs over the guarded Storage and suspends only on one
  guarded backend call; an inline driver runs it on the owning thread. The core
  rejects table reads after the first table write (a write, even with invalid
  arguments, ends the read phase, as in Pi), validates new owned work
  against each owner's final candidate, resolves submission settlements and
  task replacements at assembly, and stages session and conversation documents
  without a definition. Mutable drafts copy every placed value and are all
  revoked when the transaction prepares or aborts; comparisons hand caller
  objects only detached copies, and keys, indices and document specs accept
  exact built-ins only, so no caller hook sees the working tree or runs under
  the document cache lock. A value-identical change
  writes and publishes nothing, and adoption swaps committed values into a cache
  that never holds a candidate. Deterministic tests over the real in-memory
  backend cover the pinned Pi table and document transaction cases, and ten
  private negative controls must each fail. The exposed Session, its line,
  asynchronous commits, publication and every parity requirement remain open.

- Add an internal pinned Pi oracle for the private durable Session storage guard
  (verification only; no product, default or public API change). A bounded
  subclass of Pi's `SessionImpl` exposes its guarded Storage; 27 paired recipes
  drive it and the native lifecycle owner over real in-memory backends, comparing
  per-call outcomes, ordered backend/report/close effects and the terminal end.
  Eighteen schema-valid guard mutants must mismatch, and the native owner's
  private negative controls are rerun through the same recipes. The comparison
  also repairs a stale closure hash in the existing table-comparison manifest.
  The Session line, Tx and every parity requirement remain open.

- Add a private durable Session storage guard and lifecycle owner (internal; no
  product, default or public API change). One owner latches the first storage
  failure, reports it once, registers every guarded backend call, seals guarded
  admission on close or failure, drains calls underway and closes the backend
  exactly once, with the last call to retire performing that close. The guard
  delegates all sixteen Storage methods unchanged; reads exempt only invalid
  requests or a cancelled caller view, commit and ID mint are never exempt, and a
  call still underway when the owner fails ends with `SessionFailed`. Close
  waiters may give up without undoing the seal, drain or pending close.
  Deterministic tests over the real in-memory backend cover the pinned Pi guard
  cases and private negative controls. The Session/Tx surface, its Node oracle
  and every parity requirement remain open.

- Extend internal durable MemoryStorage with current raw-base document create,
  base replacement/version transitions, retirement, detached materialization and
  exact address/scope scans inside the same table candidate, global ID/sequence
  authority and single adoption. Mixed late failures roll back all tables,
  documents, indices and counters. Document cursors preserve Pi's ascending,
  order-ignoring behavior. The cumulative pinned comparison retains table proofs
  and adds actual document operations,14 valid semantic mutants and live native
  mixed rollback/ownership/concurrency tests. Delta/copy/numeric history/fork
  materialization and Session integration remain later slices; no product default
  or parity requirement is closed. Exact built-in document-point admission rejects
  foreign objects/subclasses before comparisons or user hooks under the authority.

- Add an internal atomic in-memory durable table engine with detached records,
  global IDs/commit sequences, replacement indices, ancestry-aware entry scans,
  marker lookup, source-lazy descending/point/head reads, minimum-cap stops,
  UTF-16 string identity and one authority for writes/reads/mint/
  close. A separate pinned comparison runs17 exported Node conformance cases and
  seven paired Node/Python recipes, with valid field/ID/sequence/index/cursor/alias
  mutants and native fault/contention tests. Recorded argument packs receive the
  existing per-operation shape/DTO validation: malformed evidence is exit2, valid
  wrong values remain mismatch1. Raw scan limit0/-1/-2/+1 boundaries are pinned
  by regression coverage, retaining actual Pi outcomes and distinct raw language
  errors without a new positivity policy. Coverage retains101 cumulative rows.
  This DE02a2a stage has no product factory or Session integration and explicitly
  refuses documents; DE02a2b raw-base/cumulative Storage and DE02b remain open,
  together with every parity row.

- Add native owned finite JSON and versioned record-tree codecs, validated
  Storage port DTOs and a bounded actual Pi value/consumed-record comparison.
  Full binary64 payloads, signed zero, lone-surrogate keys and deep ownership
  survive; IDs remain a separate safe-integer domain. Parsed Python objects with
  two UTF-16-equivalent keys reject as unrepresentable, without merging values
  or excluding individual surrogate strings. Coverage now retains99
  cumulative delivery/parity rows. Record omission and versioned envelope
  admission reject nonplain keys before hashing, comparison or copying, without
  invoking caller hooks. Owned equality/hash preserve float bits, Python numeric
  types and ordered representation; versioned record decode rejects constructor-
  only omission. The actual comparison uses16 distinct JS values and reports
  valid run mismatches as exit1 with hashed evidence, while invalid evidence is2.
  This DE02a1 seam has no Python MemoryStorage,
  Session or product-default integration; DE02a2/DE02b and all parity rows remain
  open. The preceding mandatory reference CI/upload gate was fully audited at
  `13d061d2`/CI39370449156; historical review findings remain recorded.

- Add a mandatory pinned durable-reference CI job and closed selective textual
  evidence collector, with early-failure metadata and explicit excluded DB/archive
  attestations. Local implementation does not claim hosted delivery or native
  durable parity; DE02 stays blocked until the actual pushed job/upload is audited.

- The [durable acceptance command](docs/durable-reference.md#fresh-local-acceptance)
  now bootstraps all six pinned reference families once, executes twelve exported
  storage reads and three writes with persisted readbacks before bounded timing,
  records hardware/counts, and requires four freshly derived valid mismatch
  mutants. Manifest3 binds the workload, verification tools and exhaustive95-row
  DE/P current-versus-future index. Coverage statuses and source/contract anchors
  match the ledger/plan, with future CI evidence separated from inherited local
  observations. Malformed mutation inputs fail as invalid evidence; regression
  controls distinguish negativeCLI2 from required semantic mismatch1.
  Python parity remains open; mandatory hosted
  reference CI and selective artifacts remain in DE01b3b.

- The [pinned durable reference runner](docs/durable-reference.md) now executes
  real SQLite recovery across four replay-policy combinations, durable abort
  with refused late writes, and two exported Node environment byte/argv cases.
  Six complete case families and four schema-valid semantic negatives retain
  raw provenance, effect counts and bounded typed projections. Malformed task
  outcomes fail as invalid evidence. Closed database sidecars are checked against
  physical bytes/hashes, and raw chunks must match actual settled streams.
  Python durable
  parity remains open; local workload acceptance follows in DE01b3a and mandatory
  hosted reference CI remains in DE01b3b.

- The [durable reference runner](docs/durable-reference.md) now verifies three
  pinned real cases: the existing byte-identical kernel fixture, a faux-provider
  echo/null-details round, and reset/summary context selection. A strict
  multi-case manifest hashes the complete adapter closure; collision-free
  tagged values and bounded witnessed identity/duration projections retain raw
  evidence and ID-ordered scan relations. Sparse JS arrays are rejected before
  serialization, preserving dense null/undefined distinctions. Real
  lost-field/stale-head mutants remain valid traces and fail comparison.
  Python durable parity remains open.

- A verification-only [pinned durable reference runner](docs/durable-reference.md)
  executes Pi's actual kernel and memory storage in a private exact-commit
  snapshot, validates trace, exact archived source membership and dependency
  provenance, and rejects malformed, missing or mismatched evidence. Python
  durable execution and parity remain pending. Its missing-runtime unit tests
  isolate successful prerequisites from host Node availability and version.
  The existing PTY tree-selector test also waits for the true prompt's input
  acknowledgement before sending selector commands.

- A pinned [native durable execution work order](docs/specs/2026-10-19-durable-execution-plan.md),
  upstream surface audit and evidence ledger track the authorized implementation
  campaign. Its initial import contains experiments, with no product recovery,
  session-format or default change and no completed parity requirements.

- A standalone [canonical-loop durability integration spike](docs/durable-loop-integration.md)
  replays the real native agent loop over persisted rich provider/tool receipts,
  verifies commit-before-completed-message observation and exercises hard-crash
  recovery. Product entry points, defaults and session stores are unchanged.

- An isolated [durable native run prototype](docs/durable-prototype.md) with an
  offline provider, actual native tools, SQLite task checkpoints and reproducible
  process-crash experiments. It changes no product runtime or session storage;
  unsafe interrupted tools remain explicitly blocked for inspection.

- Default Azure Responses requests now stream text and thinking through the
  shared Responses consumer, retaining Azure deployment/API-version, auth,
  cache and replay behavior. Explicit JSON client injection preserves the
  original buffered wire contract.

- Default OpenAI Responses requests now stream text and thinking incrementally,
  including xAI, Copilot Responses and custom rows selecting that API. Streams
  close at the terminal response, retain partial failed/aborted history and
  reject unfinished tool calls. Explicitly injected JSON clients retain buffered
  compatibility.

- Read the Docs build configuration for the existing Zensical documentation,
  using a dedicated locked `docs` dependency group and Python 3.14. The target
  site is published at [pipy-agent.readthedocs.io](https://pipy-agent.readthedocs.io/en/latest/)
  (project imported 2026-10-17). Hosted commands invoke
  `python -m uv` so pip's executable directory need not be on `PATH`.
  Contributor instructions cover setup and local reproduction of the build.

- `just gate` runs the lint, format and type checks once and then every test
  once. Use it when `just check` and `just test-full` are both due: the pair
  runs the tests of an escalated default gate twice. See CONTRIBUTING.md
  "Test tiers".

### Changed

- The optional `images` extra needs Pillow 13 (`pillow>=13,<14`; before,
  `>=12,<13`). Pillow 12 has known security flaws in how it reads TIFF, animated
  PNG and other files, and pipy opens images that tools return: a crafted one
  could crash pipy, use very much memory or leak leftover memory into the
  picture the model gets. To update an installed copy, repeat its install
  command with `--reinstall` from a current checkout, with every extra it had,
  for example `uv tool install --python 3.15 --reinstall '.[codemode,images]'`.
  Images look as before, apart from rounding in the pixels of a resized image
  that is taller than wide; uncompressed YCbCr TIFF images, which Pillow 12
  could not read, are now converted to PNG.
- The durable code gives shared responsibilities one owner each; behaviour,
  formats and commands are unchanged
  ([plan](docs/specs/2026-12-22-durable-refactoring-plan.md)). The ordinary
  print, terminal, RPC and SDK routes share how a session is selected
  (`ordinary_selection.py`), what a start composes (`ordinary_start.py`) and
  how a command line resolves and opens it (`ordinary_startup.py`). The
  durable product session leaves its store (create, open, bind) to
  `durable_product_store.py` and its model, settings and tool catalog to
  `durable_product_configuration.py`. Starting a run, ending a failed one,
  delivering to an observer and waiting for a compaction each have one
  implementation; streamed partials (`generation_partial.py`) and the abort
  settlement of a tool call (`tool_abort.py`) are modules of their own, and
  the RPC server's threads for `bash`, extension commands and `/mcp` have one
  owner (`durable_rpc_threads.py`).
- DE25e: the calls of a durable parallel tool round run at the same time,
  as in Pi 1.5. The scheduler's main drain runs a round lane: the run it
  reserved and the round's other calls run side by side in owned slots, at
  most 8 at once (`ROUND_CONCURRENCY`; Pi has no bound, a ninth call starts
  when one of the first eight ends). A call that becomes runnable while
  others run (a due sleeper, an operator's retry) joins them, and a call that parks on a wait
  frees the main drain for the work it waits for. A round in a child
  conversation an owner awaits still runs one call at a time on the
  owner's drain. Calls start in
  call order and complete in any order: each appends its result and runs
  `afterTool` as it ends, so the transcript holds a round's results in
  completion order, while the round's settlement, `afterTools`, the next
  request and the completed view read them in call order. A live earlier
  call no longer holds a later one; an ended earlier call still needs its
  valid result, and a later call of a round can no longer refuse an
  operator's retry of an earlier one. A call held for an operator no
  longer stops its siblings: they run beside it and keep their results.
  Live tool events keep call order: a running call's start and progress
  show once every earlier call of its round has shown its result, so a
  live stream matches its replay; a call that runs a nested call shows
  with it. Sequential rounds, abort, terminate,
  handoff and `maxTurns` are unchanged. P22 now holds with the bound,
  the live event order and the one-at-a-time child-conversation rounds as
  its declared differences.

- Durable scheduler transactions no longer page through the whole task and
  conversation tables (DE45g2). The scheduler reads its record mirror, the
  committed task graph of the Session line; ended task chains leave it, and
  work below an ended chain, or an ended task a caller names, is read back
  by key. A warm one-tool run makes 98 Storage reads instead of 206, a run
  amid 1,000 idle conversations reads 7 rows instead of 8,159, and 256
  ended tasks leave nothing in the mirror and end in 0.88 s instead of
  20 s. `TaskScheduler.inspect()` reads ended tasks from Storage while the
  Session is open; after close it returns the live chains and the 64 tasks
  that left the mirror last.
- New sessions are durable by default (DE44h). With `PIPY_DURABLE_DEFAULT`
  unset, `pipy`, `pipy -p`, `--mode json` and `--mode rpc` create a durable
  session: a private SQLite store `<timestamp>_<id>.sqlite` in the
  workspace's session bucket (in memory with `--no-session`, no session file)
  that resumes a killed or crashed run once on the next open; the SDK's
  `create_product_session` creates an in-memory durable session and
  `open_product_session(session_path=...)` runs an interrupted run at its
  next `submit`. Reopen with `pipy -c`, `pipy --session <id>` or `pipy -r`;
  an existing session follows its
  own binding under every value (a store opens durably, a JSONL tree with the
  legacy executor). Roll back with `PIPY_DURABLE_DEFAULT=0`: new sessions use
  the legacy JSONL executor again, nothing is converted. Under the default
  `pipy -c` stops with a choice when the latest session is a JSONL tree (open
  it with `--session`, migrate it with `pipy durable migrate`, or use `0`).
  What a durable session does not run yet refuses by name before any input
  is admitted (a start before any session file) and names
  `PIPY_DURABLE_DEFAULT=0`: no configured provider outside the interactive
  terminal (which starts without a store until `/login` and `/model` chose
  one; there is no offline fake model), an SDK caller's live `ProviderPort`
  (pass a `DurableProviderProfile`), the `prepare_loadout` cases DE44zj
  still refuses, `before_agent_start` beside listed MCP servers and
  `mcp_servers_change` beside the built-in MCP; the editor's `/import` shows
  a notice, and `/reload` keeps the bound extensions and MCP servers. An
  interactive durable session writes no `pipy-session` workflow record, so
  `--goal`, `--slug` and `--root` refuse `workflow_record`, and `--verbose`
  says it draws no startup chrome. The
  offline smoke test, the SDK examples, the parity score and the parity
  conformance scripts select `PIPY_DURABLE_DEFAULT=0` for the fake provider, and the test suite runs under `0` unless a test sets the
  switch. [Durable sessions by default](docs/sessions.md#durable-sessions-by-default)
  · [DE44h refusal table](docs/specs/2026-12-09-durable-de44-slices.md#de44h-refusal-table)
- Durable system-state edges (DE44x): under `PIPY_DURABLE_DEFAULT=1` a
  startup `--fork` whose child binds extension or MCP tools (or
  `tool_search`, `codemode`) no longer refuses `not_supported` when the
  forked branch carries system messages (a native tree the ordinary loop
  wrote, or a store that copied one): the child adopts them as a migrated
  store's seed does, is marked `history_agent` and sends the ordinary
  loop's request for the same fork; an imported declaration its catalog
  does not offer, or an imported removal of a tool it does not offer,
  refuses `imported_history` before any store exists (a stage now refuses
  such a removal too, `imported_tools`, also with the built-in tools
  alone, whose reopen binds the history agent).
  `pipy durable migrate reverse` after extension or MCP use now also
  completes for a branch written before system messages: while a migrated
  store's seed is in the context no system message moves ahead of it (Pi
  `leadWithSystem` does not apply to imported native history), so the
  agent's first row stays where its entry stands, as the ordinary loop
  keeps a later system message on such a branch, and the export proves it.
  Children of such a context keep that order.
- Durable imported system state (DE44r): under `PIPY_DURABLE_DEFAULT=1`
  `pipy durable migrate stage` binds extension and MCP tools also for a
  branch whose history carries the ordinary loop's prompt sections and
  tool declarations (before, it refused `unsupported`). The agent's
  prompt sections now carry the ordinary loop's section names
  (`preamble`, `tools`, ..., `cwd`, `mcp_servers`), so a migrated session
  continues with the request the ordinary loop sends on the same tree and
  patches a changed section by name. An imported declaration the bound
  catalog does not offer as declared refuses the stage
  (`unsupported: imported_tools`, naming it). An open without extension
  or MCP tools continues such a session with the agent, which removes the
  imported declarations the workspace no longer offers. `migrate reverse`
  of a session that ran with extension or MCP tools now exports the
  agent's system rows as native system messages instead of refusing; the
  ordinary loop then continues the tree without declaring anything new.
  A branch written before system messages still refuses reverse there,
  as does a store after a run bound a catalog without a tool its history
  declares or removes (until a run with the tool back).
  Stores written before keep their `pipy-system-prompt` section until
  their next request replaces it.
- Durable catalog drift (DE44p): under `PIPY_DURABLE_DEFAULT=1` the
  ordinary routes (`pipy -p`, `--mode json`, `--mode rpc`, plain `pipy`
  and the ordinary SDK) continue a session with other tool flags, without
  an MCP server or extension it was created with, with a server that
  lists other tools or after an extension tool's declaration changed;
  before, each refused `tools`. As Pi durable takes the current tools at
  each prepare, the new catalog is offered from the next run on (the
  earlier template stays in `bindings` with its catalog), calls of
  removed tools stay in the history, and a run recovered after a kill
  keeps the catalog it started with: under a narrower one a withdrawn
  tool's call settles `tool_unavailable` or, after its intent,
  `interrupted`. A store `pipy durable` or the explicit durable SDK
  created with tools still refuses `tools` there. A session switch to
  another ordinary store takes the switching session's catalog there
  instead of refusing `incompatible`. Stores whose catalog changed cannot
  be opened by an earlier pipy.
- Durable tool calls validate their arguments as Pi 1.5.0 does
  (DE45c-R3, U49): pi-schema's coercion (`"42"` to 42, `1` to `"1"`,
  `"TRUE"` to `true`, a single value to a one-item array, an optional
  `null` dropped) before and after `beforeTool`, and an `invalid_arguments`
  result with Pi's `Validation failed for tool "<name>":` text, one line
  per failing keyword and the received arguments. A broken structured
  output is reported with pi-schema's first error. The tool runs with the
  arguments the call committed, without a second check. The ordinary loop
  is unchanged. See `docs/durable-tools.md#argument-validation-as-pi-de45c-r3`.
- An aborted durable tool call settles its result through `afterTool`, as
  Pi 1.5.0's tool abort handler does (DE45c-R4, U45): `aborted`,
  `interrupted`, `abandoned` or `tool_unavailable`, skipped only at the
  last attempt the restart limit allows. A model-issued call's result
  carries what the call reported so far; a nested call's result discards
  it (and reports no cut of it). The result, also a hook's replacement, is
  bounded by the tool's output limits. A model-issued call writes its own
  result entry, so an aborted call that may have run now reads
  `Tool <name> was aborted` instead of the uncertain-result text. See
  `docs/durable-hooks.md`.
- Durable Harness results take Pi's shape (DE24e2d): a `tool_unavailable`,
  `invalid_arguments`, `blocked` or `aborted` result has no output and one
  coded `error` diagnostic, which the model reads in a `<harness>` block
  (`[error (blocked)] Tool call blocked: <reason>`) and a nested caller
  gets with its code. `afterTool` hooks read the message as
  `ToolHookCall.message`; a blocked result no longer has details. Stored
  results of these calls change: a result the tool task writes in its
  `call` phase (`tool_unavailable`, `invalid_arguments`, `blocked`) is
  stored in a version 2 receipt while its diagnostic applies (until a hook
  makes it a success), and the completed projection's `tool_output` is that
  stored output (with any text a hook gave it); the `aborted` and
  `tool_unavailable` results the generation's abort closure writes have no
  receipt and no `tool_output`, only the rendered block and
  `details.code`. Earlier stores read unchanged. A message longer
  than a result can hold (a tool's `prepare_arguments` error) is shortened
  to the diagnostic budget instead of faulting the tool task. See
  `docs/durable-tools.md`.
- The durable usage ledger `pi.usage` is stored in Pi 1.5's spelling
  (P19u): the counters `cacheRead`, `cacheWrite`, `totalTokens` and
  `cacheWrite1h`, and `cacheRead`/`cacheWrite` in the cost (which keeps
  `input`, `output` and `total`), as document version 2. Stores written with
  the earlier spelling (version 1) open unchanged and read in the new
  spelling; the first generation or compaction commit that opens the
  ledger stores it as version 2, even without a change, after which an older pipy refuses that document
  (no downgrade). A version 1 ledger that is not what the earlier writer
  stored (its three buckets, complete non-negative entries, entry-ID
  settlements) refuses the migration. The headless CLI's run output
  (`pipy-durable-output`) is now version 3: `completed.usage` carries the
  ledger in the new spelling. See
  `docs/specs/2026-12-08-durable-p19u.md`.

- `MemoryStorage` keeps its indexes incrementally (DE-memidx): a batch
  changes the stored state and Pi's sorted index lists in place and a
  journal undoes a refused one, so a commit no longer rebuilds or copies the
  whole store (6,000 single-entry commits: 16.6 s before, 0.2 s after). An interrupt during the undo of a refused batch reruns
  it, so a single interrupt never leaves the batch half applied (one that
  lands as an inverse fails can end the undo early); a batch
  that is neither stored whole nor undone raises from its commit without a
  receipt of its own and leaves the store refusing every later call.
  Behaviour, ordering and
  refusals are unchanged. The portable JSONL store applies a call's
  batches to a detached copy of its published state and swaps it in after
  the markers are written, so a call that fails or is interrupted before
  then still leaves the published state as it was (a refused batch still
  publishes the batches before it); recovery replays each marker in place
  instead of building a candidate state per marker.
- DE16/P10 and DE17 are accepted (2026-12-09). Each condition of the
  DE16/P10 checklist and each DE17 criterion names passing tests on Memory
  and SQLite, process tests included; DE31a/DE31b's handle submit was the
  last replay. A new case pins that a saved deferred poll whose binding is
  missing on the new host faults without a paid resend. No runtime change.
- Every DE16/P10 condition and DE17 criterion holds (2026-12-09; DE17's
  U50 since 2026-12-10), each naming passing tests on Memory and SQLite,
  process tests included; DE31a/DE31b's handle submit was the last replay.
  Formal acceptance waits
  for the integrated `just test-full` and pinned chain. New cases pin a
  saved deferred poll whose binding is missing on the new host (faults
  without a paid resend) and a charge cut off until the restart limit.
  See `docs/specs/2026-11-30-durable-de16-remainder-slices.md`.
- Publication filters no longer thaw whole table writes (DE28f).
  `StorageWrite.head` gives a write's table, record, conversation, terminal
  task state and owner task; the completed projection, document observers,
  conversation views, the task graph, context retention and submission
  waits read it, so a watcher adds a constant to a publication instead of a
  copy of it (one completed projection used to add about 20,000 thawed
  tokens to a 24 KB publication on another conversation).

- Durable stores with tool tasks upgrade one way (DE25a): pipy migrates
  stored `pi.tool` version 2 tasks to version 3 when it opens them, and an
  older pipy then refuses the store (`unavailable`, without writes). There
  is no downgrade path, as with Pi's version bump; copy a store first if an
  older version must still read it. See
  [durable tools](docs/durable-tools.md#tool-rounds-de25a).

- Test speed, round 3: the durable TUI process tests wait for the PTY
  output to end instead of a fixed 10 s join after each exit. The
  queued-prompt RPC test aborts its held run instead of letting teardown
  wait 5 s. The checkpoint mutation tests run the unmutated comparison once
  per module. On atlas with six workers, paired runs took 547 → 458 s for
  full and 421 → 366 s for durable (two-run means, shared host). On macOS,
  SQLite's `F_FULLFSYNC` dominates the remaining time; with temporary files
  on a RAM disk the same suite took 281 / 292 s.
  [Round 3](docs/specs/2026-11-30-test-speed.md#round-3).

- Durable delta application resolves object keys through a per-batch
  UTF-16 index instead of scanning every key on each miss, so a batch of
  new keys is linear rather than quadratic. Results and stored bytes are
  unchanged; the six 4096-operation delta tests dropped from about 26 to
  1.4 worker-seconds. [Measurements](docs/specs/2026-11-30-test-speed.md#delta-key-resolution).

- The test tiers reuse the isolated test home for theme state and the native
  draft-tracker observations for independent mutation cases. Durable children
  on Python 3.15 defer additional runner and interactive SDK imports.
  [Four-worker measurements](docs/specs/2026-11-30-test-speed.md#round-2).

- On Python 3.15, durable Storage, SDK and CLI subprocesses load interactive
  adapters and provider re-exports on demand. On a shared Mac, two six-worker
  full-suite runs took 466 / 429 s, down from 558 / 478 s.
  [Sandbox results and gate status](docs/specs/2026-11-30-test-speed.md).

- Durable product stores now upgrade one way. Every admission, keyed or not,
  writes the latest generation and a run document. Opening a store whose first
  input carried a request key under the earlier single-input format rewrites
  its header. Older pipy versions refuse such stores, so copy a store first if
  an older version must still read it.
  See [durable product sessions](docs/durable-product-session.md).

- The durable completed projection reports `ended` on healthy Session close
  (formerly `session_closed`), `failed` on observed Session failure, and
  `aborted` when acquisition is cancelled.

- Durable commit publications identify document updates with `kind="change"`
  and retirements with `kind="retire"`. Session ends expose `kind="closed"`
  or `kind="failed"`, with the original exception on the failed variant.

- Durable Sessions expose `observe_commits(observer)`. Hosts receive stored
  commits before scheduler wakes and abort signals, and can detach. A failing
  observer receives its own error and the Session continues delivering to peers.

- Durable Session reporters now receive one `SessionReport(kind, error)`.
  The first failure seals the Session and reports the original exception once
  with kind `storage_failed`. Host listener errors use `listener_error`.

- Speed up local test gates without reducing the case inventory: collection
  resolves each test file once, and Scheduler race tests use real
  admission/barrier events. JSON-only task-runtime mutants reuse a
  module-scoped three-backend capture with per-case copies. Full runs keep
  `--dist=loadfile`: work stealing was slower on a shared machine. Local
  `just check` and `just test-full` are the gates; Actions is manual-only.

- Fuzzy search ranks like Pi again (Pi `8c03fef4d`, #11220): a query that
  appears as contiguous text scores by its best occurrence instead of only by
  the first scattered match, so `opus` finds `claude-opus` before models whose
  provider prefix happens to hold o, p, u in order. This orders the `/model`
  and `/thinking` selectors and the slash menu. The `/resume` search matches
  each session field separately, as Pi's does: a token found as text in the
  name ranks first, then text in the id or working directory, then a
  scattered match in the name or working directory; ids match only as text,
  and no token matches across two fields. pipy still does not search message
  text and keeps its own sorts.

- The native durable Storage port commits batches, as Pi durable release 1.5
  does: `commit(batches, receive)` stores each batch as one atomic commit with
  its own seq, checked against the batches before it, stops at the first batch
  that Durable's own checks refuse, reports each stored batch to `receive`, and
  returns `CommitResult(stored, refused)`. SQLite stores a call in one
  transaction. `commit_writes()` commits one batch for code that writes a
  Storage directly. The durable Session still sends one batch per call, and a
  commit's outcome is now the Session writer's to judge, not the storage
  guard's: a commit stored before its storage call failed is published before
  the Session fails, and a backend's optional `publishing` scope runs each
  publication. See [batch Storage commit](docs/durable-reference.md#batch-storage-commit-r15-3).

- Generic durable tasks now end at the restart limit instead of parking, as Pi
  durable release 1.5 does. When the scheduler reserves a task that was cut off
  that many times in a row, it ends the task `faulted` with detail
  `{"reason": "restart_limit"}` before resolving or migrating its definition. The
  limit is read at that reservation, so a higher limit lets the task run, and a
  task that ended stays ended whatever a later owner's limit. A store written by
  an earlier version with a task at or past the limit ends it the same way.
  Nothing parks any more. See
  [restart limits](docs/durable-restart-parking.md#generic-tasks-at-the-limit-r15-2c).

- The [durable reference comparisons](docs/durable-reference.md) have their
  last withdrawn restart cases back, from actual Pi durable release 1.5 runs: a
  task at the restart limit with a newer definition ends `faulted` before it is
  migrated, a seeded control whose definition is missing inspects as blocked
  `missing_task` and is orphaned as before, and an enabled owner ends a seeded
  control whose migration failed `faulted` before the explicit orphan action.

- Native durable tool and generation tasks now end themselves at the restart
  limit instead of parking, as Pi durable release 1.5 does. A tool call cut off
  that many times in a row, safe replay included, is not run again: it ends with
  an error result that keeps its retained output and details and says so, its
  task fails with detail `{"reason": "restart_limit"}`, and the run continues.
  A generation cut off in its prepare, request or tools phase fails the run the
  same way without another request. A committed receipt still settles unchanged
  at the limit. See
  [restart limits](docs/durable-restart-parking.md#built-in-restart-limit-endings-r15-2b).

- The [pinned durable reference runner](docs/durable-reference.md) and every
  comparison phase now execute Pi durable release 1.5.0 (`f9a26365`) instead of
  1.4.0. The drivers use the 1.5 API, and every expected capture that 1.5
  changes was replaced from an actual 1.5 run. Each comparison phase has a
  recorded [disposition](docs/durable-reference.md#release-15-dispositions-r15-1b):
  the restart parking and Product retry comparisons and the parked cases of four
  more phases are withdrawn, because 1.5 removed parking and `retryTask()`, and
  where native behavior has not caught up with 1.5 yet, a declared divergence
  names the bridge slice that owns it. Native durable behavior is unchanged.

- The [pinned durable reference runner](docs/durable-reference.md), its CI job
  and every comparison phase now require Node v26.13.0 with npm 11.20.0 instead
  of v26.12.0; one runtime pin in the reference contract replaces the literals
  the phases checked separately. The reference itself stays Pi durable release
  1.4.0 until the release 1.5 re-pin. The native import attestation of the
  restart comparison family now counts only repository sources, so a virtual
  environment inside the checkout no longer makes those comparisons refuse.

- Codex GPT-6.1 Sol now uses a 500K context window, matching Pi `5712b134e`;
  its 128K output limit and other Sol rows are unchanged.
- `just catalog-drift` now requires a manifest timestamp from the last seven
  days. Old, invalid, missing or future timestamps fail as input errors;
  `--snapshot` explicitly permits historical or unstamped input and labels
  the report. Azure comparisons now use Pi's `azure` provider table.
- Python 3.15 is explicitly supported alongside 3.11–3.14. CI adds full tests,
  Linux/macOS real-PTY checks, and Linux runtime-required codemode probes on
  3.15. The optional codemode guest remains pinned to CPython 3.14.7.
- The README now starts with installation, provider setup, product sessions,
  MCP, codemode, and automation. Detailed workflow recorder, external CLI
  capture, Claude hook, and sync instructions moved to
  [Workflow capture and sync](docs/workflow-capture.md). The backlog and parity
  overview reflect the MCP merge and October maintenance/evaluation work;
  contributor review guidance follows the current diminishing-returns policy,
  and `AGENTS.md` reflects the public repository status.

- Escape queued between a Codemode nested read and continuing computation now
  reaches the existing input waiter. The builtin product runner retains raw
  input ownership through executable cleanup, preserving intentional outer
  terminal transitions and foreign-I/O handoffs.

- Generic Chat Completions adapters now retain buffered reasoning and structured
  replay details across same-target continuation and resume. Exact-target
  provenance and focused compatibility flags preserve foreign-history privacy;
  Mistral native thinking and Chat streaming remain separate work.

- Mistral now retains ordered native unsigned thinking across same-target
  continuation and durable resume. Native replay uses content arrays and
  `prefix:false`, omits foreign thinking and forwards no opaque signatures.
  Canonical history provenance is `mistral-conversations`; existing `mistral`
  routing, Chat Completions endpoint and buffered transport remain unchanged.

- The architecture's extension history is replaced by a short overview and a
  [current extension runtime map](docs/extension-runtime.md) covering component
  ownership, activation, generation publication, queues, and shutdown. Existing
  anchors and the controlling transactional reload contract are preserved.

- Documentation now starts with a concepts guide and explicit fake-versus-real
  setup paths, with compact agent-loop/storage diagrams and navigation grouped
  by audience. Mobile navigation supports keyboard opening, bounded focus,
  Escape-to-close, and focus return without changing desktop navigation.

- Five existing catalog metadata values now match the pinned Pi snapshot:
  Sonnet 5.5 cache-read accounting on Anthropic/Copilot, both Sonnet 4.5 context
  aliases and Mistral Small's context. Model overrides, maximum output and
  effort behavior are unchanged; twelve behavior-dependent differences remain
  explicitly deferred in the catalog triage.

### Removed

- `pipy durable retry-task`, the durable SDK's `DurableProductSession.retry_task()`
  with its `DurableTaskRetry` acknowledgement, and the `continuation_failed`
  error code are removed, because Pi durable release 1.5 removed same-task
  retry. Durable work that has not ended runs again on a later `resume` with a
  higher `--restart-limit` (SDK `restart_limit`) or `Infinity`, which the five
  remaining durable commands accept. New-attempt authorization with
  `authorize-retry` is unchanged. See
  [restart limits](docs/durable-restart-parking.md).

- Durable task inspection no longer has the `restart_parked` field (the
  `TaskInspection` that `DurableProductSession.inspect()` returns, and the
  `pipy durable inspect` JSON), and `restart_limit` is no longer a hold reason,
  so `resume` no longer returns `held` for it, because nothing parks any more. A
  pending task at the limit inspects as plain pending work until its next
  reservation ends it; `restart_count` and `restart_limit` stay.

### Fixed

- A durable session offers an MCP or extension tool whose parameter is itself
  named `default`, `const`, `enum` or `examples` and has an `int64` bound. The
  name was taken for the schema keyword, so the bound stayed and the tool was
  left out.
- A session that RPC `new_session`, `fork` or `clone`, or the same change in the
  terminal or SDK, starts from a durable session keeps what was set in its
  source: automatic compaction and retry, queue modes and thinking level.
  Automatic compaction switched off with `set_auto_compaction` came back on in
  the new session, with its paid summaries.
- A git package without a ref follows the repository's default branch, also
  when an entry with a branch (`repo@dev`) was installed first. Installing the
  plain entry over it, removing the `@dev` one and `pipy update` all left the
  checkout on `dev`.
- The error text of a failed extension command is stripped of control
  characters in print and JSON mode too, before it reaches stderr.
- The durable execution environment's shell no longer drops output that waits
  in the pipe when its reader was held up for more than 100 ms after the
  command's exit, as on a loaded host.
- A durable session opens again while a background job of an earlier `bash` call
  is still running, such as a dev server. Print, JSON, RPC, terminal and SDK
  sessions used to refuse with `store_guard_held` until the job ended; now one
  line warns that it can still change files. The refusal stays when a `bash`
  call was cut off by a crash or by closing the session, and for commands that
  cannot show the warning (`pipy durable inspect`, renaming, deleting, an SDK
  session without a `diagnostic_sink`).
  [Details](docs/durable-tools.md#closing-a-running-posix-bash-tool-de16i)
- An extension or package that does not load is named in one line at the start,
  with its reason (`import_error, SyntaxError`, `reserved_tool`,
  `missing_source`), as is an `--extension` path that holds no extension. They
  were skipped without a word, so a guard extension could be off unnoticed.
  Extensions switched off in the settings are not listed.
- Long durable sessions are summarized automatically again before they reach
  the context window. Since durable sessions became the default they ignored
  `compaction.*` and never compacted on their own, so a session that outgrew
  its window answered every further prompt with `model_error`. Print, JSON,
  RPC, terminal and SDK sessions now follow the settings, also after a session
  change; `compaction.enabled: false` switches it off. The session file keeps
  the whole history. When a summary fails, the prompt is sent with the full
  history and a line says so; after three failures in a row none is tried
  again until a `/compact` succeeds, because each one is a paid request.
  `compaction.keepRecentTokens` now takes effect in durable sessions.
- Durable sessions show the model whole `read` pages again. `read` fills the
  2000-line / 50 KB bound and then adds its `[Showing lines …]` notice; the
  durable bound counted the notice too and dropped the first lines of the
  page, so paging through a file left gaps. The bound now leaves room for a
  tool's notice (4 lines, 1 KB). `bash`, `grep`, `find` and `ls` gain the
  same, and so do nested calls. Stored results keep their projection.
- `edit` refuses a file that is not valid UTF-8 and leaves it unchanged.
  Before, one edit replaced every Latin-1 character of the file with U+FFFD
  and reported success. This deviates from Pi.
- `/login`, `/logout` and token refreshes never overwrite an `auth.json` that
  exists but cannot be read, for example after a typo. They report the
  position of the error instead; before, a login saved only its own entry and
  lost every other one.
- `-c`, `-r`, `--session`, `--session-id` and `/resume` no longer take the
  session of another directory whose path encodes to the same name, such as
  `foo/bar` and `foo-bar`. It counts as a session of another project.
- SIGTERM and SIGHUP end the default (durable) RPC mode at once with exit 143
  or 129. It used to finish the run in flight first, tool calls included. A run
  cut by a signal resumes on the next open, as after Ctrl+C.
- A login server that cannot be reached during a token refresh is a failed
  attempt that is retried. A timeout or a dropped connection used to end the
  durable run at once, or escape the ordinary Codex provider as a bare
  exception. A Codex answer that the account's usage limit is reached is no
  longer retried.
- `bash` and `!` return once the shell has exited and its output has been
  silent for 100 ms, as in Pi. A background job that kept the output open
  (`server &`) used to hold the call until it ended.
- `pipy config enable|disable` without `-l` keeps the user's own filters. In a
  project with its own list it used to replace them with the project's.
- A durable run no longer hangs for ever when a tool call ends without a
  result. The model reads an error for that call and the run goes on, also in
  a session that already hangs.
- Large integers in durable tool calls (many 64-bit IDs have no exact 64-bit
  float value, which the store requires). As an argument one is refused with
  an error the model reads; it used to hang the run. It is never rounded, also
  not when the tool wants the number as text, or text as a number. In a
  result only the structured content is dropped; the call used to be reported
  as failed although it had succeeded. An `int64` bound in a tool's schema no
  longer hides the tool, and a tool that cannot be offered is named.
- `sys.exit()` in an extension's tool, hook or command fails only that in a
  durable session. It used to hang or end the session.
- Tool or hook code that blocks no longer keeps pipy alive: a second Ctrl+C
  ends a durable session after at most 2 seconds (in the line mode a third one,
  if a hook blocks before the run started), SIGTERM and SIGHUP after at most
  10. `pipy durable start` and `resume` still wait. The interrupted call is resolved on the next open, as
  after a crash.
- A durable session waits at most 10 seconds for MCP servers at the start, as
  documented, and names those still connecting. It used to wait a minute.
- A durable session no longer stores more than 50 KB of structured content of
  a call the model made. The model never sees it, but every later request
  repeated it: eight `bash` calls with 300 KB of output took 95 MB, now 25 MB.
  RPC and JSON output leave out `structuredContent` for such a call; codemode
  scripts still get it whole.
- An answer that uses the same tool call ID twice no longer makes a durable
  session unreadable. Later calls get IDs of their own, and sessions already
  affected open again.
- Text from MCP servers and extensions is stripped of control characters
  before durable sessions print it at the start and in the line mode. A server
  could change the terminal's title or, in some terminals, the clipboard.
- The typed `/resume delete` (without the picker) deletes only the project's
  own sessions. `/resume delete Makefile --yes` used to move a project file of
  that name to the trash.
- A number after `/resume named` means the row shown there. It used to count
  through all sessions, so `/resume delete 1 --yes` could delete another one.
- A durable session continues with its own model when the default model
  changed, and a model named on the command line switches it; `-p`, JSON and
  RPC used to refuse with `incompatible`. If the model is gone or an
  unfinished run still needs it, the message names it. RPC `switch_session`
  and `/resume <file>` take the other session's model along.
- An MCP server that crashed is started again by the next call also when a
  child process keeps its output open; that child is ended after a second.
  Calls used to wait for their full timeouts.
- A `!command` header that prints another value each time (a short-lived
  token) works in durable sessions. Its output is no longer stored.
- Alt+Up takes a queued message back into the editor also after a failed run,
  and `/new`, `/fork`, `/clone` and `/resume` say that it is still waiting.
  They used to answer only `refused (busy)`, and the next prompt sent it.
- An extension tool that reports progress keeps its result. In a durable
  session a progress report that arrived late, was too large or was plain text
  could replace the result or hold the run.
- A prompt sent over durable RPC while `compact` runs no longer blocks every
  later command. It waits, commands are answered at once, and `abort` ends the
  waiting prompt too.
- An extension command in a durable session sees the session:
  `ctx.session_manager` and `ctx.conversation` were always empty there.
- `/new`, `/resume`, `/fork` and `/clone` in the durable editor keep the
  extensions' own message and entry drawings.
- `pipy remove <repo>@v1` keeps the checkout while `<repo>@v2` is installed.
  `pipy install ./dir` works in every directory, not only the one it was run
  in. `pipy install <file>.py` loads that extension; a file pipy cannot load
  is refused instead of reported as installed.
- A relative path that an earlier user install stored no longer loads the file
  of that name in the current project, trusted or not. Install it again.
- A tool that reports progress in a long durable session no longer makes the
  run read the whole history for each report.
- Answers that take more than 60 seconds arrive from every provider. All but
  OpenAI-Codex gave up after a minute and asked again, up to four times.
  `httpIdleTimeoutMs` and `retry.provider.timeoutMs` now apply to all of them
  (default 5 minutes).
- Tool calls with more than 64 KB of arguments work, such as writing a large
  file. They were cut and failed as invalid JSON. The limit is 1 MB now, and
  a call above it says so.
- Fuzzy search ranks as current Pi does (session search, model and file
  pickers).
- An extension's report after `/fork`, `/clone`, `/new` or `/resume` in the
  durable terminal names its extension again.
- A session change (`new_session`, `clone`, `fork`, `switch_session`) sent
  right after the response to `bash` or `/mcp` over durable RPC no longer
  fails with `busy`.
- A reference's or an extension's diagnostic on the durable print, JSON and
  SDK routes starts with one `pipy: `, not two.
- A tool result longer than 65,536 characters completes (DE45g-F6). It used
  to end as `Tool failed (invocation_exception).` on the durable path and as
  an error result in the ordinary loop, with its output lost. A result has
  no length cap now, as in Pi: the durable store keeps the whole text and
  the model reads its bound (Pi's head window and `truncated` diagnostic for
  a tool with Pi's limits), the ordinary loop passes it whole, and image
  notes are no longer left out of a long result. Extension, MCP,
  `tool_search` and codemode keep their own 64 KiB bounds.
- An answer longer than 262,144 characters completes with the whole text
  (DE45g-F3). A durable generation used to end `faulted` with "Durable
  generation is incompatible" and no answer, the ordinary loop refused the
  provider result, and a stopped turn cut its streamed text; an assistant
  message now has no length cap, as in Pi.
- A durable SQLite store applies a document delta to the committed current
  state it kept instead of replaying every delta since the document's base
  (DE45g-F4): a partial no longer reads every partial before it (100 →
  200 chunks: 2.0x CPU instead of 2.9x). Each partial still materializes
  the whole partial document, which grows by one block per 4,096
  characters, so at 1,000 → 2,000 chunks the CPU still grows 2.75x (F4
  stays open for that term).
- JSON lines (RPC and `--mode json`, ordinary and durable) write an
  unpaired surrogate as its `\uXXXX` escape, as `JSON.stringify` does: a
  prompt with one no longer ended the ordinary RPC session with
  `UnicodeEncodeError` or stopped the durable RPC events after
  `turn_start` (DE44zg).

- A durable fork or clone of a migrated session whose imported history
  carries system messages now binds the agent its parent binds (DE44q
  with DE44r): without extension or MCP tools the child sent the
  imported prompt without the ordinary sections the parent's agent adds,
  so its first request differed from the parent's (and from the ordinary
  loop's on the same tree). The child records that binding in its
  header (`history_agent`), so it also holds after a reset or handoff
  left no system message in the copied context. A clone of such a store
  before its first run whose branch lacks a declaration the agent adds,
  a child after the catalog dropped an imported tool (also before the
  agent's run removed it, and a clone of such a child), and a
  startup `--fork` of such a store before its first run no longer refuse
  `not_supported`.
- A durable codemode call row of a call that resolved with an error
  result's value (a paid call's provider-declared failure) no longer
  reads "Tool pi_codemode__models_classify failed": as Pi's `finishRow`,
  its `error` is the result's error diagnostics, absent without any
  (DE38b6).

- A native session tree now keeps an assistant message's requested
  thinking level (Pi `thinkingLevel`, which a durable answer records), so
  `pipy durable migrate reverse` exports a migrated session's answers from
  a reasoning model instead of refusing them as lossy (found by the DE44g
  live rehearsal).
- Durable and ordinary provider error classification matches pi-ai 1.5.0
  (U61, DE45c-R2): a Zhipu/Z.ai usage-limit error (code `1308`) and every
  other provider-limit body such as a Google `Quota exceeded` 429 are no
  longer retried, LiteLLM's `ContextWindowExceededError`, z.ai's `Prompt
  exceeds max length` and an HTTP 413 count as context overflow and
  compact (a 413 whose body Pi reads as a rate limit is retried instead), and the retry patterns gain Pi's newer gateway, HTTP/2 and
  capacity wording while status codes no longer match inside longer
  numbers. The HTTP adapter classifies the whole raw error body and keeps
  only the label `provider_error_class`, never the body's text; a
  retryable body behind a non-retryable status (a 400 "model is at
  capacity") is retried, and a structured HTTP 413 (Codex, Bedrock) counts
  as overflow. See
  `docs/durable-sleep-retry.md#native-provider-settings-and-recovery`.
- A durable run with a pending unoffered tool call (an inspection of the
  live store) is no longer reported held: `resume` drives it to its
  `tool_unavailable` result instead of stopping, and the ordinary SDK's
  `submit` no longer raises `durable run is held` for it.
- Opening a durable store that another process owns as writer now refuses
  `busy` instead of `unavailable` (ordinary print and JSON:
  `pipy: durable session unavailable: busy`; `pipy durable rpc`,
  `pipy durable tui` and ordinary `--mode rpc`: `Durable command
  unavailable: busy`; the SDKs: `DurableProductError("busy")`), as
  `pipy durable inspect` and the viewer already did (found by DE44g).
- pipy imports again under Python 3.11: the durable scheduler's phase-name
  map (DE39d) had a `MappingProxyType` dataclass default, which Python
  3.11 refuses as mutable; it now has a default factory.
- `retained-tool-reporting-v1.manifest.json` declared the two raw
  differences DE33f had removed from the reporting comparison, so the
  reference runner refused it and its nine descendant phases with
  `Reporting declared scope`. The manifest now matches the script, and
  `tests/durable/test_comparison_configurations.py` checks every comparison
  manifest against its script without running the reference.
- An MCP server's SSE `retry` field padded with leading zeros
  (`retry: 00000000000000000000015`) is read by its value, as Pi reads
  it: the HTTP transport waits 15 ms before it reconnects, as for
  `retry: 15`, and a field of only zeros means 0 ms. A field with more
  than 18 significant digits is still ignored (DEV-97).
- The `grep` fallback (no `rg` on `PATH`) roots the global git excludes
  file at the working directory as rg 16 does, by whole path components:
  searching a repository from its subdirectory `sub` with a global
  `subd/` line no longer reports `subd/f.txt`, while `subd.txt` and the
  other allowed files stay. `find` keeps fd's string-prefix rooting. With
  rg 15 the native search still reports that file (a version difference
  the differential tests name).
- A durable generation's stored answer records the thinking level its
  request asked for in a field of its own (`thinking_level`, Pi's
  `thinkingLevel`), on the streamed and the polled path, as Pi 1.5.0 does
  (bridge U50, DE17). `provider_thinking_level` keeps the level the
  provider used, which replay reads, so later requests send what they sent
  before. Canonical codec version 4 stores the field only when set:
  answers without a level keep their old bytes, stored answers read with
  none, and a response receipt saved before the field still settles (with
  the level when it holds a provider result). An aborted partial records
  none.
  Durable RPC messages show `thinkingLevel` and `pipy durable` JSON output
  `thinking_level`.

- An async durable commit whose callback returns once an operation it did
  not await reports `done()` is no longer refused with
  `PendingTxOperations`: the operation's own done callback could still be
  queued on the loop. A done operation is no longer counted as pending,
  so such a commit gets its own outcome (for a creation hook that
  failed, `CreationInterrupted`).
- `apause()` no longer hangs while a durable task waits for a conversation
  it owns whose task is at its restart limit, needs a migration to a newer
  definition, or was aborted by that task (DE31j2): the drain that runs
  the awaited work now faults, migrates or cleans up that child while
  paused, as it does when scheduling is enabled.
- A durable tool whose structured output is nested deeper than the schema
  check can follow under a recursive `output_schema` no longer fails its
  task: the value breaks the contract like any other mismatch (a
  model-issued call loses it and the host is told; a nested call gets an
  `invalid_structured_output` error with `root: nested too deeply`).
- Durable generation reads `images.blockImages` per request, as the
  ordinary loop does: `block_images` on `define_generation` and
  `DurableProviderProfile` also takes a getter such as
  `SettingsManager.get_block_images`, read once per dispatch (and deferred
  poll; a failing getter faults the run and cancels the remote job), and
  `pipy durable start/resume`, `tui` and `rpc` pass the workspace's
  settings (the project's only when trusted). Before, the value was fixed
  per definition and the headless CLI never blocked images.
- Durable generation sends images as the ordinary loop does: a model without
  image input gets the `(tool image omitted: model does not support images)`
  placeholder for tool result images, and with `block_images=True` (Pi
  `images.blockImages`, new input of `define_generation` and
  `DurableProviderProfile`) tool result images become `Image reading is
  disabled.` and seed attachments are dropped with that line on the latest
  user message. Before, durable requests sent every image unchanged. The
  committed entries and the frozen request keep their images (Memory and
  SQLite). Image input is read from the given spec's `input`, so a
  hand-built spec must declare `("text", "image")` to send images.
- The tool-details ABI inventory pinned a stale `session_tree.py` digest, so
  `scripts/durable_details_comparison.py` refused with "Details
  disposition/source drift". The digest is refreshed, and
  `tests/durable/test_details_comparison.py` now calls `configuration()`, so
  an unrefreshed inventory fails the durable tests.
- A native bash command whose output stream fails now has its process group
  killed and its direct child reaped before the durable session releases its
  store. A hard-killed host can still leave a running grandchild.
  [Process cleanup and recovery](docs/durable-tools.md#closing-a-running-posix-bash-tool-de16i)

- A stored durable commit reaches host observers before an internal observer's
  error fails the Session. If Storage also raises after storing the batch,
  the Session reports the observer error separately and fails with the storage error.

- Keep durable `resume()` errors within the public SDK boundary when explicit
  close races an inspection read. Original and coalesced waiters receive the
  fixed `DurableProductError("closed")`, while admitted work and cleanup retain
  their existing ownership and cancellation behavior.

- Codex SSE responses now close when explicitly retired before their first
  read and on every parser exit, including provider errors and sink failures.
  Shared HTTP code owns cancellable raw-payload streaming; Codex authentication,
  WebSocket fallback and retry policies remain with the Codex adapter.

- Provider requests now omit thinking from a different provider, API or model,
  matching Pi's replay behavior. Model switches preserve visible text and
  tool-call/result correlations without exposing historical thinking as text.
  Same-model signed/redacted reasoning and original stored history are retained.

- Workflow archive append/finalize operations now serialize across local threads
  and processes, preventing writes after finalization and stale appends from
  recreating retired records. Automatic capture start, event, stop and prune
  share identity ownership so old cleanup cannot delete a replacement mapping.

- The nested-call cancellation regression test waits for the queued call and
  checks its durable settlement order separately from caller-thread completion
  order, removing a scheduling-dependent CI failure without changing runtime
  cancellation behavior.
- OAuth discovery no longer waits for the body of an answer it does not
  use, as Pi's discovery cancels it: a 404, 502 or other failure status of
  a metadata URL is acted on at its headers, so a server whose error body
  stalls no longer holds the sign-in up until the request's time limit (and
  then fails it). The OAuth fetch also follows a redirect without waiting
  for the redirect's body, as Node's `fetch` does, also for registration and
  token requests. A fetch passed to the OAuth library
  (`adapt_oauth_provider(provider, fetch=...)`) takes the new
  `discard_unless_ok` argument. See
  [the OAuth library](docs/mcp.md#the-oauth-library).
- In JSON and RPC mode, the `toolResult` message of a tool that ran other
  tools (a `codemode` script, or an extension tool through
  `ctx.execute_tool`) carries the record of those calls as its own
  `nestedCalls` field, as Pi's `ToolResultMessage` does, in `turn_end`,
  `agent_end` and `get_messages`. Before, it was inside the message's
  `details`, which no longer hold it; the message keeps the rest of the
  result's details. `tool_execution_end` still has the record in its
  `result.details`. See
  [the event vocabulary](docs/automation-rpc.md#event-vocabulary-pipy-must-emit).
- A codemode call's nested call whose arguments are over 8 KiB (or past
  the record's 32 KiB in all) shows the first 200 characters of them in a
  resumed session's row and in the HTML export, as Pi's codemode rows show
  each call's `args` preview, instead of only `[<n> argument bytes]`: the
  codemode result keeps them in `details.argumentPreviews` beside the
  `nestedCalls` record, whose arguments stay bounded. See
  [codemode](docs/codemode.md#nested-evidence-and-availability).
- The export's credential redaction withholds a quoted value that the text
  ends inside to the end of the text: a 200-character argument preview (or
  an error cut to its bound) that stops inside a password no longer shows
  the rest of it after the first word. See
  [the export](docs/export-distribution.md).
- A call to a tool that is not declared, or not callable from a codemode
  script or `ctx.execute_tool`, is answered `Tool <name> not found`, Pi's
  text (`agent-loop.ts` `prepareToolCall`), instead of
  `unknown tool: <name>`. See
  [tool exposure](docs/extension-api.md#tool-model).
- An MCP request that is cancelled or times out keeps its HTTP event
  stream, as in Pi: pipy sends `notifications/cancelled` and goes on
  reading, and resuming, the stream that answers the request, so a log
  message or a tool list change the server sends there afterwards still
  arrives. Before, giving the request up closed its connection and dropped
  them. See [HTTP servers](docs/mcp.md#http-servers).
- An MCP server's event stream that ends before the `Content-Length` it
  announced is a network failure, as for Node's `fetch`. The
  server-to-client stream counts it against its five retries even when it
  delivered events, so a server that keeps cutting it short no longer has
  it reopened for ever. A response stream cut that way fails its request,
  or is resumed, with that error.
- Each `notifications/tools/list_changed` and
  `notifications/resources/list_changed` starts a listing of its own, as in
  Pi, so a listing the server does not answer no longer holds up the next
  one until it times out. Of listings that overlap, the one that ends last
  is kept, as in Pi, also when it was asked for first. See
  [server connections](docs/mcp.md#server-connections).
- In JSON and RPC mode the `toolResult` message of an extension tool that
  ran other tools with `ctx.execute_tool` carries its nested-call record
  (the message's `nestedCalls` field, see above) and the rest of the
  result's `details` in `turn_end`, `agent_end` and `get_messages`, as a
  `codemode` result's message does and as Pi records
  the nested calls on every tool result message. Before, only `codemode`
  messages had it; the record was in `tool_execution_end` only. See
  [the event vocabulary](docs/automation-rpc.md#event-vocabulary-pipy-must-emit).
- A codemode script whose `image()` call passes the output limit of
  16,777,216 characters fails also when it catches the `ValueError`: the
  run has failed before the error is raised, so the output after it and
  the script's `store()` writes are dropped, as Pi's `output()` fails the
  script before it throws. Before, a script could catch the error, go on
  and succeed. See [images](docs/codemode.md#images).
- `/reload` declares again every tool that was declared before it, not
  only MCP tools, once the tool registers before the next prompt starts:
  a `deferred` extension tool that `tool_search` loaded and that the
  reloaded extension registers in a `before_agent_start` handler is
  declared in the next request without another search, as in Pi; one that
  registers after the next prompt started has to be loaded again. Before,
  such a tool was dropped when `--tools`, `--exclude-tools` or
  `defaultTools` were given, and otherwise declared again whenever it
  registered. A tool `/tree` restores while it is `hidden` (the
  resource tools while no server offers resources, a tool of a disabled
  server) is not declared, and once the next prompt has started it has to
  be loaded again when it comes back, as in Pi; before, it was declared
  again without a search. See [Reloading](docs/mcp.md#reloading).
- A tool that `tool_search` loaded under a `--tools` list that does not
  name it, and that its server lists again or an extension registers again
  as `direct`, leaves the active tools for good, as Pi applies the loadout
  on every refresh: when it is `deferred` again it has to be loaded again.
  Before, it was declared again without a search. A name restored from the
  session that the list does not let be active stays pending until the
  next run starts, as in Pi. See [MCP tools](docs/usage.md#mcp-tools).
- The entries of `ctx.tools` (and of `ctx.get_all_tools()`) carry the
  tool's `output_schema` and `execution_mode`, as Pi's `AgentTool` entries
  do, so an extension tool that runs others can tell which return typed
  results. See [running other tools](docs/extension-api.md#running-other-tools).
- An MCP server with `auth.provider` is sent the `--api-key` of the
  session when the server names that key's provider, before a stored login
  or the Codex login, also for a provider an extension registered, as Pi's
  runtime key replaces the stored credential. A provider that signs in with
  OAuth only (`openai-codex` without a `models.json` `apiKey`, or an
  extension provider with `oauth`) then gets no token, as in Pi. Before,
  `openai-codex` was sent the Codex login and an extension provider never
  got the key. See [a provider's token](docs/mcp.md#a-providers-token).
- An SDK product session with `mcp` sends a server whose entry has
  `auth.provider` that provider's token, from `auth.json`, the environment,
  `models.json` and the Codex login in the default files, as a `pipy`
  session does and as Pi's SDK resolves it through its model runtime. Before,
  such a server got no token in an SDK session. See
  [codemode, tool search and MCP](docs/sdk.md#codemode-tool-search-and-mcp).
- An API key stored as `!command` in `auth.json` runs once per process and
  its first result is kept, for model requests and for MCP `auth.provider`
  requests, as Pi caches it. Before, it ran for every MCP request and for
  every provider construction. A `models.json` `apiKey` command still runs
  every time, as in Pi. See
  [credential command helpers](docs/providers.md#credential-command-helpers).
- pipy's own rows that a tool renderer resolver wraps (`next()`'s
  renderers for a built-in tool, `codemode` or an MCP tool) draw the
  context they are called with: its `args`, `content`, `details`,
  `is_error`, `is_partial` and `expanded`, as Pi's renderers draw the
  arguments, result and options they are given. A wrapper that passes
  `dataclasses.replace(ctx, args=..., content=...)` can now change or
  withhold what they show; before, they drew the call's own arguments and
  result whatever the context held. The `edit` diff preview is left out
  under other arguments. See
  [tool rendering](docs/extension-api.md#tool-rendering).
- A codemode script's nested calls are part of codemode's result rows, as
  in Pi's codemode renderer: renderers that replace codemode's, or the
  generic row a resolver chose, no longer show pipy's nested-call lines,
  and a resolver that wraps codemode's rows gets them in the result part,
  also while the script runs (its `render_result` is called with empty
  `content` once the script made a call, and `details` holds a
  `nestedCalls` record of the calls, which the wrapper can change or
  clear). Captured output writes them as
  they run only for codemode's own rows. The export page's "Nested calls"
  section is unchanged. See [codemode](docs/codemode.md) and
  [tool rendering](docs/extension-api.md#tool-rendering).
- Renderers drawing a call for the HTML export (`/export`, `/share`) are
  told `execution_started=True`, as Pi's export renders every call as
  started; before it was false, so a renderer that waits for execution drew
  the call as not started.
- An extension tool whose handler raises fails the call with the
  exception's message as its error result, as Pi's agent loop reports
  `error.message` (Pi's docs tell extension authors to throw to fail a
  call); the type name stands in for an empty message. Characters that
  would steer a terminal become spaces (line breaks and tabs stay) and the
  text is bounded like other tool output. A caller through
  `ctx.execute_tool` or a codemode script gets the same text. Before, the
  result was only `extension tool error: <exception type>`. A raising
  `prepare_arguments` reports its message the same way, without the tool
  name (before: `<name>: prepare_arguments raised <exception type>`). See
  [extension API](docs/extension-api.md).
- A tool renderer's call context has `is_error` set once the call failed,
  as Pi takes `isError` from the call's current result for both phases, so
  a custom `render_call` drawn again after the result in the terminal
  (Ctrl+O, a resize, `invalidate()`) can mark the failure. Before, the call
  context always said `False`. The HTML export draws a call before its
  result, with `is_error` false, as Pi's export does. See
  [tool rendering](docs/extension-api.md#tool-rendering).
- A tool renderer resolver's `next()` gives renderers for the calls to
  `codemode`, as Pi's codemode tool brings its `codemodeRenderers`: they
  draw the rows pipy draws for codemode (in the terminal and the HTML
  export the script output without the `Script completed` header), so a
  resolver can wrap them there and in captured output. Before, `next()` gave
  `None` for `codemode`, and a resolver that returned `None` without
  `next()` left codemode's own result rows in place instead of the generic
  row. An extension tool named `codemode` that has renderers keeps them.
  See [tool rendering](docs/extension-api.md#tool-rendering).
- A registered extension tool without renderers is what a tool renderer
  resolver's `next()` returns, as Pi's registered definition, so
  `next() or mine` no longer fills in for it. An extension tool that
  replaces `codemode` without renderers is drawn with the generic rows,
  partial results included, in the terminal and left to the page in
  `/export` and `/share`; before, it got the built-in codemode rows, which
  hid its partial results and treated its output as a script's (see
  [tool rendering](docs/extension-api.md#tool-rendering)).
- `/share` uploads the page `/export` writes, as Pi's `/share` uploads its
  `exportToHtml` page: the session's system prompt, and the tool calls drawn
  with the loaded extensions' renderers and resolvers and the session's MCP
  tool titles. Before, the shared page had no system prompt and drew only MCP
  calls, titled from their pipy names, so custom MCP renderers and resolvers
  were lost. The page is drawn on the session's thread before the upload
  starts, so no extension code runs on the upload's thread. `pipy --export`
  still runs no extension code. See
  [export](docs/export-distribution.md#artifact-shape).

- `/reload` with `--tools` or `--exclude-tools` given keeps an extension
  tool that `tool_search` loaded declared, as Pi's reload keeps every active
  tool the filters allow; before, only loaded MCP tools came back. See
  [tool search](docs/mcp.md#tool-search).
- An extension's `ctx.set_active_tools([...])` that names `codemode`
  activates the built-in `codemode` also when nothing selected it before:
  pipy registers it then (one runtime self-test), as Pi has it registered
  inactive. Before, the name was dropped. See
  [the tool model](docs/extension-api.md#tool-model).
- `ctx.get_all_tools()` keeps listing an MCP tool that its server withdrew,
  or whose server was disabled, with exposure `hidden`, as Pi's
  `getAllTools` does. It stays neither declared nor callable, and `/mcp`
  does not count it. See [when tools change](docs/mcp.md#when-tools-change).
- An MCP server's tools keep the order they were registered in when the
  server announces a new tool list, as Pi keeps the place of a tool it
  registers again: a list that orders them another way, or drops a tool
  and offers it again, leaves them where they were, and a new tool comes
  after the server's others. Before, the new list's order replaced it, so
  of two tools that match a `tool_search` query equally well the other one
  could come first after the change (see
  [MCP](docs/mcp.md#when-tools-change)).
- A `!` glob in the `extensions`, `skills`, `prompts` or `themes` settings
  matches as Pi's minimatch does for `**/`, which also matches no directory:
  `"extensions": ["!**/builtin:mcp"]` now turns MCP off, where before it
  matched nothing and the servers still started. See
  [turning MCP off](docs/mcp.md#turning-mcp-off).
- A `!` glob in the `extensions` setting is read as Pi's minimatch reads
  it, braces and extended globs included: `"extensions":
  ["!builtin:{mcp,codemode}"]` or `["!builtin:+(mcp|codemode)"]` now turns
  MCP and codemode off, where before both matched nothing and the MCP
  servers still started. As in Pi, the `!`, `+` and `-` entries for a
  built-in extension are also tried on the path relative to the settings
  file's directory (`!../builtin:mcp` in a project's settings), and
  `pipy config enable|disable builtin` replaces such entries too. pipy's own
  `-` and `+` entries in `skills`, `prompts`, `themes` and `extensions` use
  the same globs, so a `*` there no longer crosses a `/` or matches a
  leading dot. pipy ports minimatch and brace-expansion for this
  ([decision](docs/decisions/2026-10-15-minimatch-globs.md)). See
  [turning MCP off](docs/mcp.md#turning-mcp-off).
- An unknown `--extension builtin:<name>`, Pi's `builtin:llama.cpp`
  included, ends the startup as in Pi: `Error: Failed to load extension
  "builtin:<name>": Unknown built-in extension: builtin:<name>`, the hint
  `Hint: Start without extensions using "pipy -ne".` and status 1 (before:
  `pipy: Unknown built-in extension: ...` and status 2). `--list-models`
  ignores it, as Pi's does.
- The codemode page's `store()`/`load()` example reads the page of an MCP
  call from `structuredContent`, and the page says that an MCP tool returns
  its whole `CallToolResult` (`content`, `structuredContent`, `isError`), as
  Pi's documents it. Before, the example read the fields off the envelope
  and would raise `KeyError`. See [codemode](docs/codemode.md).
- An HTTP MCP server that takes longer than 30 seconds to accept
  `notifications/initialized`, or another notification or response pipy
  sends it, no longer fails: as Pi does, pipy waits for that acceptance
  with no deadline, and closing the connection ends the wait. A request
  still times out after the server's `timeout`. See [MCP](docs/mcp.md).
- The streamable HTTP transport of the MCP library
  (`StreamableHttpTransportOptions`) waits for a server to accept a
  notification or a response with no deadline by default, as Pi's transport
  does; `send_timeout_ms` sets one. Before, a transport built without that
  option failed after 30 seconds. See
  [what exists as a library](docs/mcp.md#what-exists-as-a-library).
- `pipy mcp login` and `/mcp login` open the browser as Pi does: with
  `open` on macOS, `rundll32` on Windows and `xdg-open` elsewhere, in a
  session of its own without pipy's input and output, and without waiting
  for it. Before, Python's `webbrowser` ran on the sign-in's thread, so a
  launcher that blocked (a `BROWSER` command, `osascript` on macOS) delayed
  the prompt for the pasted address and made `--timeout` late. See
  [sign-in with OAuth](docs/mcp.md#sign-in-with-oauth).
- A stdio MCP server whose transport cannot start one of its threads (the
  interpreter is out of threads) is killed and the connect fails with that
  error. Before, closing the connection then waited without end. See
  [what exists as a library](docs/mcp.md#what-exists-as-a-library).
- A `!command` value (an API key, or an MCP server's `env`, `headers` or
  `oauth.clientSecret` value) runs with no stdin, as in Pi, so `!cat` or a
  command that asks a question can no longer read a piped prompt or RPC
  input, or wait for the terminal.
- `pipy mcp logout` and `/mcp logout` sign out even when a token refresh
  holds the server's refresh lock for the whole 25-second wait: the
  credentials are then deleted anyway, as Pi deletes them, instead of the
  sign-out failing with `Timed out waiting for another MCP OAuth token
  refresh`. A refresh that is answered afterwards may store its tokens
  again, as in Pi. See [MCP](docs/mcp.md#the-credentials-file).
- Closing a stdio MCP server on macOS with Python 3.11 or 3.12 now ends a
  child of the server that outlives it and keeps its stdout or stderr open:
  the transport waits for the server's exit with a kqueue there (Python has
  no `os.waitid` on macOS before 3.13), so the exited server stays unreaped
  and its process group keeps getting the SIGTERM and SIGKILL of the close,
  and of the exit hook, until the pipes close, as with Pi. Before, the
  server was reaped at once and such a child was never signalled. See
  [MCP](docs/mcp.md).
- A codemode row no longer freezes after 256 nested calls: the live row
  keeps the latest 256 (past that the oldest finished call goes for each
  new one), so the latest calls and failures stay visible, as Pi's renderer
  shows the latest of every call. The collapsed
  `... (N earlier calls, ctrl+o to expand)` counts every call left out, and
  an expanded row starts with `... (N earlier calls, not kept)` when calls
  were let go. Before, later calls were not shown at all. The `nestedCalls`
  record in the result is unchanged (the first 256 calls, `complete: false`
  past that). See [codemode](docs/codemode.md#nested-evidence-and-availability).
- A tool renderer resolver that wraps the renderers `next()` gives for a
  built-in tool keeps the row's live parts, as a wrapper of Pi's built-in
  renderers does: a wrapped `edit` row shows the diff preview while the
  call runs, and a wrapped `bash` row shows `Elapsed` from the start and
  ticks it every second until the result, with the output so far above it.
  Before, both were missing until the result arrived. A resolver that
  leaves the row to the generic renderers (returns `None`, or renderers
  without callables) still gets neither, as in Pi. See
  [tool rendering](docs/extension-api.md#tool-rendering).
- With a `--tools` allowlist, `set_active_tools` (and adding tools to the
  selection) drops an MCP-named tool the allowlist does not let be
  activated, as Pi's `_applyToolLoadout` does, instead of keeping it in the
  selection. Before, a later re-registration of such a tool as `deferred`
  declared it without any activation or `tool_search` load.
- An `auth.json` that starts with a UTF-8 byte order mark is read (Pi
  `stripBom`), by the auth store and by the provider token an
  `auth.provider` MCP server sends. Before, such a file read as empty, so a
  stored login was ignored and the server asked for sign-in.
- A `!command` value (auth `api_key`, `models.json` keys, MCP `env` and
  `headers` values) is read as Pi reads it: the output is decoded with
  invalid UTF-8 replaced by U+FFFD (before, it made the value unavailable)
  and trimmed with JavaScript's `trim()` whitespace set, so a byte order mark
  or U+3000 around the value is dropped while U+001C to U+001F and U+0085,
  which Python's `strip()` removed, are kept.
- A built-in extension's `extensions` entries follow Pi's override rules
  (`isEnabledByOverrides`, `applyAutoloadDisabledPatterns`): a `!pattern`
  glob such as `!builtin:mcp` or `!builtin:*` turns it off, which was ignored
  before, so MCP stayed on and its servers launched. `+builtin:<name>` and
  `-builtin:<name>` now name one exactly (before they were globs, so
  `-builtin:*` turned all three off; in Pi it matches none). In the user
  array a `-` entry wins over a `+` entry, which wins over a `!` entry,
  whatever their order (before, the last matching entry won). A matching
  `!`, `+` or `-` entry in a trusted project's array decides, the last one
  winning (before only `+` and `-` entries counted there).
  `pipy config enable|disable builtin <name>` replaces every `+` or `-`
  entry that names the built-in exactly (also `./builtin:<name>`), so an
  earlier `-` entry cannot keep it off. See
  [turning MCP off](docs/mcp.md#turning-mcp-off).

- A typed `/skill:<name>` line whose skill does not exist or cannot be read
  goes to the model as typed, as in Pi, after pipy reports why; and a typed
  skill, template or custom command line meets the `input` hooks before it
  is expanded or refused, also when it cannot run. Before, such a skill line
  was refused locally before the hooks ran and reached neither the hooks nor
  the model. An empty template or custom command still sends nothing. See
  [event hooks](docs/extension-api.md#event-hooks).
- The calls a tool makes, from a codemode script or with
  `ctx.execute_tool`, no longer count against the per-turn tool budget
  (`--tool-budget`, default 50), as Pi has no limit on them. Before, one
  script with about 50 calls spent the whole turn's budget: its later calls
  failed with `tool budget exhausted` and the model could call no further
  tool that turn. The budget now counts only the calls the model makes. See
  [running other tools](docs/extension-api.md#running-other-tools).
- An extension tool's `ToolResult(terminate=True)` works as in Pi: when
  every result of the tool calls of one model response asks for it, the run
  ends after those results without the automatic follow-up provider turn. A
  `tool_call` hook that blocks a call can ask the same with
  `ToolBlock(reason, terminate=True)`, and JSON and RPC `tool_execution_end`
  show `result.terminate: true`. Before, the documented field did not exist.
  See [ending the batch](docs/extension-api.md#ending-the-batch).
- An extension tool can publish partial results while it runs with
  `ctx.on_update(ToolResult(...))`, Pi's `onUpdate`: each one replaces the
  one before in JSON and RPC `tool_execution_update`, in a calling tool's
  `on_update` and in the call's live row, published on the session thread
  also when the handler's own thread sends it. Before, the docs promised a
  progress callback that handlers did not get. See
  [partial results](docs/extension-api.md#partial-results).
- A nested call that waits for its turn behind a `sequential` tool's call
  starts at once, as in Pi: its start event (JSON and RPC
  `tool_execution_start` with `parentToolCallId`) and its live row come when
  it is asked for, not when its turn comes, and one that never runs because
  its calling tool or script ended gets its end event too. Before, such a
  call was missing from the live rows and the event streams while it
  waited, and a withdrawn one had no events at all. See
  [running other tools](docs/extension-api.md#running-other-tools).
- `bash` reports its live output as Pi does: each partial result is the
  output so far (the last 2000 lines or 50 KB, with `truncation` and
  `fullOutputPath` in its `details` once it is cut), for JSON and RPC
  `tool_execution_update` and for an `on_update` callback of
  `ctx.execute_tool`. Before, each update carried only the next chunk, so a
  consumer that replaces the previous partial result, as Pi's clients do,
  lost the output before it. See
  [the event vocabulary](docs/automation-rpc.md#event-vocabulary-pipy-must-emit).
- Another session in the same run (`/new`, `/resume`, `/fork`, `/clone`,
  `/import`) no longer keeps what the extensions registered after they
  loaded: the tools, tool renderer resolvers and MCP servers registered
  from a `session_start` handler, a command or a tool are gone, as in Pi,
  whose new runtime loads the extensions again. Before, a `session_start`
  handler that called `register_tool_renderer` added its resolver once more
  for every new session, so it was asked once per session for every row, and a
  tool or server a command registered stayed in the next session. See
  [tool rendering](docs/extension-api.md#tool-rendering) and
  [MCP servers](docs/extension-api.md#mcp-servers).
- A model call to an extension tool prepares its arguments once: such a call
  runs as a parent that may call other tools, and that path prepared the
  call's arguments a second time instead of running those the `tool_call`
  hooks saw. The agent loop now hands the parent runner the prepared,
  hook-checked arguments, as the direct path does.
- An extension dialog's `timeout` counts down in the terminal, as in Pi:
  `ctx.ui.select`, `input` and `confirm` show the seconds left in their
  title and are cancelled when they run out (`None`, or `False` for
  `confirm`). Before, only RPC mode honoured it and a terminal dialog
  meant to expire waited for ever. See
  [extension UI](docs/extension-api.md).
- Extension `input` hooks see all input Pi shows them. An RPC `steer`,
  `follow_up`, or `prompt` sent during a run meets the hooks when it is
  queued, before its skill or template is expanded, as Pi's
  `_queueUserInput` does; a hook may handle it (`disposition: "handled"`,
  nothing queued), and the hooks do not see it again when it runs. A
  skill or template line typed into a session meets them before its
  expansion too. Before, both skipped the hooks, so a redacting or
  filtering extension was bypassed. A `prompt` sent as a run ends is
  expanded once (it could be expanded twice). See
  [commands in a prompt](docs/automation-rpc.md#commands-in-a-prompt) and
  [event hooks](docs/extension-api.md#event-hooks).
- Another session in the same run (`/new`, `/resume`, `/fork`, `/clone`,
  `/import`, and the RPC and SDK operations that do the same) is a new
  session for the extensions and the tools, as in Pi: the extensions get
  `session_shutdown` and then `session_start`, with `reason` `new`,
  `resume` or `fork` and the file of the session that follows or came
  before, and the tool selection starts again from the configured tools,
  so a selection an extension made, a tool `tool_search` loaded and a
  `codemode` that MCP servers turned on are gone. Before, extensions got
  neither event and every tool but the MCP ones stayed as it was. The
  `session_shutdown` at exit has `reason` `quit`. See
  [reloading](docs/mcp.md#reloading) and
  [event hooks](docs/extension-api.md#event-hooks).
- Tool selection follows Pi: a name in `--tools`, `--exclude-tools` or the
  `defaultTools` setting that no tool has is ignored with a notice instead of
  stopping startup, so a global `defaultTools` that names one project's
  extension tool no longer breaks every other project. An extension's
  `ctx.set_active_tools([...])` ignores unknown and `hidden` names and applies
  the others, where before one unknown name refused the whole selection. A
  tool that is registered again as `hidden` (an extension's withdrawn tool,
  also through `/reload`, or the MCP resource tools once no server offers
  resources) leaves the active tools, so a tool that `tool_search` had
  loaded has to be loaded again when it comes back. See [tool options](docs/usage.md#tool-options).
- `images.blockImages` also keeps the `@image` attachments of the user's
  turn from the model, as in Pi: the user message gets the line `Image
  reading is disabled.` in their place. Before, they were sent. See
  [providers](docs/providers.md#size-of-tool-result-images-and-images-settings).
- Inline images on Kitty-protocol terminals (kitty, Ghostty, WezTerm, Warp):
  a JPEG, GIF or WebP tool result image is converted to PNG and drawn, as Pi
  does, when Pillow (the optional `images` extra) is installed. Before, only
  PNG images were drawn and the others showed their text line, which is
  still what happens without Pillow. See
  [images in tool results](docs/tui-workflow.md#images-in-tool-results).
- MCP over HTTP: compressed answers work, as with Pi's `fetch`. The
  transport's default fetch asks for `gzip` and `deflate` and decodes an
  answer in those codings, a JSON body as a whole and an event stream as
  it arrives. Before, a server or proxy that compressed its answer (or a
  configured `Accept-Encoding` header) made every request fail. See
  [what exists as a library](docs/mcp.md#what-exists-as-a-library).
- MCP config: with `"clientRegistration": "cimd"` a `callbackUrl` whose
  path is `/callback` once dot segments are removed (`/a/../callback`) is
  accepted, as in Pi. See [configure servers](docs/mcp.md#configure-servers).
- `!command` config values (provider keys, MCP `env` and `headers`) discard
  the command's stderr and accept up to 1 MiB of stdout, as Pi does. Before,
  stderr counted toward a 64 KiB limit, so a helper that logged a lot
  resolved as unavailable. See
  [credential command helpers](docs/providers.md#credential-command-helpers).
- Project trust: a `trust.json` that starts with a UTF-8 byte order mark is
  read, as Pi reads it, instead of failing as unreadable.

- Codemode: a script's output is laid out as Pi lays it out, so the model
  can tell where one item ends and the next begins. With more than one
  `text()` item, each starts with a `==> text N/M <==` line, and what the
  script printed (`print()`, writes to `sys.stdout` and `sys.stderr`)
  follows all other output in one `<console_output>` block. Before, the
  items ran together. A script can also hand a tool arguments of up to
  16 MiB as JSON (a large file for `write`); before, a call over 1 MiB ended
  the script as a sandbox failure, and now larger arguments raise
  `ValueError` in the script. A tool's reply to a script counts the UTF-8
  bytes of non-ASCII text against its 16 MiB limit instead of 6-byte
  escapes, so a 6 MB accented result reaches the script. See
  [writing a script](docs/codemode.md#writing-a-script).

- Extension tools: calls that tools make of other tools
  (`ctx.execute_tool`, codemode scripts and their `submit()`) now follow
  Pi's execution mode. A tool registered with
  `ExtensionTool(..., execution_mode="sequential")` (Pi `executionMode`)
  has its calls run one at a time, in the order they were asked for, while
  other calls run beside them; a call made inside the running sequential
  call does not wait for it. Before, every nested call ran at the same
  time, so two calls of a tool with shared state could overlap. See
  [running other tools](docs/extension-api.md#running-other-tools).

- Security: the key given with `--api-key` is no longer sent to an MCP
  server whose `"auth": {"provider": "<provider>"}` names another provider
  than the one of the model the session starts with. Such a server gets
  that provider's own token, or none, as in Pi; before, it was sent the
  `--api-key` key of any provider. See
  [a provider's token](docs/mcp.md#a-providers-token).

- Security: an MCP server URL with a non-ASCII host is now written in
  punycode as Pi's URL parser writes it (UTS #46, nontransitional), so
  `https://faß.de/mcp` connects to `xn--fa-hia.de`; before, Python's
  network code mapped it to `fass.de`, another domain, and sent it the
  configured headers and tokens. OAuth resource checks, stored sign-ins and
  callback ids use the same host, and a host Pi refuses makes the URL
  invalid. pipy now depends on the `idna` package
  ([decision](docs/decisions/2026-10-15-idna-hosts.md)).

- Keep token-count fields such as `totalTokens` and `tokensBefore` in native
  HTML/JSONL exports instead of redacting them, so exported sessions re-import
  with every assistant message and compaction. Prefixed secret keys such as
  `access_token`, `OPENAI_API_KEY=` and `GITHUB_TOKEN=` inside text are now
  redacted too.

- Reject malformed scalar metadata in workflow archive exports before it can
  leak nested payloads or be stringified into labels; keep errors field-only.

- Serialize automatic capture starts per platform session and clean up owned
  files when mapping publication fails.

- Escape terminal controls in all human workflow catalog fields and summaries,
  preserving stored records and JSON output.

- Refresh context files and system-prompt replace/append inputs on `/reload`,
  removing stale text after edits or deletion while retaining explicit prompt
  precedence, project trust filtering and conversation history.

- Refuse native session export paths that alias the backing session and publish
  exports atomically, preserving existing output on failure. Exports are now
  owner-only (0600) and replace destination symlinks rather than their targets.
- Require imported session cwd paths to be directories, supporting copied-only
  replacement for non-directory paths.
- Reserve private import destinations exclusively so concurrent imports and
  dangling symlink collisions cannot overwrite sessions; clean up failed copies.

- Treat invalid UTF-8 auth-command output as unavailable without exposing it.
- Bound auth-command capture and terminate the owned process group on timeout.

- Enforce image attachment byte budgets during descriptor reads, including file growth.

- Kill and reap clipboard image helpers that hang after stdout closes; reject
  unfinished execution and clean up the owned POSIX process group.

- Treat invalid UTF-8 release notes as unavailable so startup and `/changelog`
  remain usable without modifying the changelog file.

### Added


- `pipy config inherit builtin <name>` puts a project's setting for a
  built-in extension (`mcp`, `codemode`, `tool-search`) back to inherit, as
  the inherit state of Pi's config list does: it removes the `+`, `-` and
  `!` entries of `.pipy/settings.json` that name `builtin:<name>`, and a
  bare `builtin:<name>`, so the user settings decide again. A `!` glob that
  only matches it, such as `!builtin:*`, stays. `inherit` always writes the
  project settings (`--scope global` is refused) and needs a trusted
  project. Before, a project's entry could only be flipped between `+` and
  `-`. See [turning MCP off](docs/mcp.md#turning-mcp-off).
- `ExtensionTool(prepare_arguments=...)` (Pi `prepareArguments`): a callback
  that receives a call's parsed arguments before validation and returns the
  arguments to validate and run. If it raises, the call ends with the
  exception's message as its error result. See
  [extension tools](docs/extension-api.md).
- The automation fake provider (`--native-provider fake --native-model
  fake-tools`) asks for one `bash` call (`echo hi`) when the prompt starts
  with `TOOLCALL`; the RPC conformance gate checks the tool events of that
  call (`json_mode_tool_events`).
- TUI: images in tool results (MCP screenshots, codemode `image()`,
  extension tools) are drawn inline after the tool row in terminals that
  speak the Kitty graphics protocol (kitty, Ghostty, WezTerm, Warp, Herdr)
  or iTerm2 inline images, as Pi's `ToolExecutionComponent` draws a pi-tui
  `Image`. `terminal.showImages` (default on) and `terminal.imageWidthCells`
  (default 60) are honoured; `PIPY_IMAGE_PROTOCOL=kitty|iterm2|none`
  overrides the detection. Under tmux or screen, in other terminals and in
  non-terminal output the row keeps the `[Image: [<mime>] <w>x<h>]` line.
  See [images in tool results](docs/tui-workflow.md#images-in-tool-results).
- Images in tool results (MCP tools and resources, codemode `image()`,
  extension tools) are processed as Pi processes them before they are
  stored, shown and sent: an image larger than 2000x2000 pixels or 4.5 MB
  of base64 is scaled down, with a text that gives the original size and
  the coordinate scale, and an image of another type than PNG, JPEG, GIF or
  WebP is converted to PNG. `images.autoResize: false` turns the resizing
  off. This needs the new optional extra `images` (Pillow); without it the
  images are sent as before. See
  [providers](docs/providers.md#size-of-tool-result-images-and-images-settings).
- `images.blockImages: true` keeps tool result images from every provider
  request; each becomes the text `Image reading is disabled.`. The terminal
  still draws them, as in Pi.
- An `input` hook can return `InputHandled` (Pi's `{action: "handled"}`):
  later hooks do not run and no run starts. A handled prompt of `--print`
  prints nothing, `--mode json` writes only the header, an RPC `prompt` is
  answered with disposition `handled`; a typed line starts no run.
- In RPC mode every extension has the client as its UI, as in Pi:
  `ctx.has_ui` is true, `ctx.ui.select`, `confirm`, `input` and `editor` are
  `extension_ui_request` dialogs the client answers, and `set_status`,
  `set_widget` (lines of text), `set_title`, `set_editor_text` and
  `paste_to_editor` are requests without an answer (`setStatus`,
  `setWidget`, `setTitle`, `set_editor_text`). `select`, `confirm` and
  `input` take Pi's `timeout` option (milliseconds); in RPC mode the dialog
  then ends with its default. Before, extensions had no UI in RPC mode and
  only `/mcp` sent requests.
- `StreamableHttpTransportOptions(fetch=...)`: a program that builds on
  `pipy_harness.native.mcp` can pass the function that sends the HTTP
  requests of a transport, for a proxy or a network of its own (Pi's
  `fetch` option). See `pipy_harness.native.mcp.http_fetch`.
- `pipy_harness.native.mcp.oauth.flow.adapt_oauth_provider(provider)`: a
  program that builds on pipy's MCP library can connect an HTTP MCP server
  that wants OAuth with any OAuth client provider and a store of its own,
  with a shared refresh after a 401 and a step-up authorization for more
  scope (Pi's `adaptOAuthProvider`).
- Keybindings: new action `app.message.copy` (default `ctrl+x`), which can
  be rebound in `keybindings.json`. The sign-in screen of the `/mcp`
  manager copies the authorization URL with it, as Pi's does; before, the
  key was fixed to Ctrl+X.
- A tool renderer's `ToolRenderContext` has Pi's call fields:
  `tool_call_id`, `cwd`, `execution_started`, `args_complete`,
  `is_partial`, `show_images`, `duration_ms`, `last_component` and
  `invalidate()`, which draws the call's row again from any thread. See
  [Tool rendering](docs/extension-api.md#tool-rendering).

- An extension tool can give `prompt_snippet` and `prompt_guidelines`, as
  Pi's `promptSnippet` and `promptGuidelines`: the default system prompt
  lists the tool with its snippet and adds its guidelines to the rules
  while it is declared, and a codemode script sees the guidelines with the
  tool's description. `ctx.get_all_tools()` reports `prompt_guidelines`, and
  the loadout of `prepare_loadout` gains `get_exposure`, `get_namespace` and
  `get_prompt_guidelines`. A tool that replaces `codemode` or `tool_search`
  is shown with its own texts. See
  [Extension tool metadata](docs/extension-api.md#extension-tool-metadata).

- A codemode script may start with Pi's options line,
  `// @options: {"max_output_tokens": 2000, "timeout_ms": 60000}`: a budget
  for the result's text (up to 16000 tokens in pipy) and a deadline for the
  whole script. A script without `timeout_ms` now has no deadline, as in Pi;
  before, every script was stopped after 120 seconds. See
  [Writing a script](docs/codemode.md#writing-a-script).

- `read` attaches JPEG, PNG, GIF and WebP files as images, after a `Read
  image file [<type>]` line, as Pi's `read` does; before, it returned an
  error for images. pipy does not resize or convert images: one over
  2000 x 2000 pixels or 4.5 MB of base64, and a BMP, is left out with Pi's
  `[Image omitted: ...]` text, as is a file that is cut short or malformed.
  An `@file` reference still refuses an image and points to `@image:`.
  A codemode script gets an image as the block
  `{"type": "image", "data", "mimeType", "note"}`, which `image()` shows,
  and a text file as its text. See [Writing a script](docs/codemode.md#writing-a-script).

- A codemode script that calls `bash` gets Pi's structured result,
  `{"output", "truncated", "full_output_path", "exit_code",
  "wall_time_seconds"}`, also when the command exits with a non-zero code,
  which no longer raises `ToolError` in the script. `output` is not cut to
  the 2000 lines or 50 KB the model sees: it holds up to 1 MiB, and longer
  output keeps its first and last 512 KiB, with the full output in
  `full_output_path`. See [Writing a script](docs/codemode.md#writing-a-script).

- Optional Python codemode: install the pinned CPython 3.14.7 WASI runtime with
  `pipy codemode install`, check it with `pipy codemode status`, and opt in via
  `defaultTools: ["+codemode"]` or `--tools +codemode`. Sequential calls to
  advertised native builtins use normal validation, policy, hooks, budgets and
  cancellation. Every script starts a fresh worker with a 120-second wall limit
  (tool time included), 256 MiB memory and bounded output; unavailable codemode
  is omitted with one warning and no interpreter fallback or automatic download.
- Codemode child lifecycle in TUI/JSON/RPC, bounded parent nested-call evidence
  reconstructed on resume/tree, and owner-only full-output spilling on display
  truncation. Only parent results enter durable/provider history. Completed tool
  effects are not undone after failure, timeout or abort. Agent-loop settlement
  and recording now share the direct/nested pipeline without changing direct calls.
- Runtime-required isolation and production delivery tests, PTY Escape/replay
  coverage, and an isolated paired-measurement driver. Recorded live initial pair
  and interactive use passed; the repeat retained correct facts but failed the
  prescribed one-script pattern (two scripts/eight reads). Measurements are
  descriptive, not a general performance claim. See
  [CM1 acceptance](docs/specs/2026-10-09-python-codemode-acceptance.md).

- Images in tool results. A tool result can hold images next to its text:
  the session file stores them, JSON and RPC `toolResult` messages carry
  them, and every provider adapter sends them to the model as Pi does (see
  [providers](docs/providers.md#thinking-images-and-current-limits)); a
  model whose catalog row lists no image input gets the text `(tool image
  omitted: model does not support images)` instead. A tool row shows an
  image as `[Image: [image/png] 640x480]` after the result's text, live,
  after a resume and in an HTML export, where the terminal cannot draw it, and the export page shows the
  images themselves after the result. An image an MCP tool returns and an
  image resource read with `read_mcp_resource` now reach the model as
  images, where they were the text `[image <mime> omitted]`; see
  [images in results](docs/mcp.md#images-in-results). A codemode script
  shows an image with `image(value)` (an MCP image block, a base64 `data:`
  URL or a dict with `image_url`); the result attaches it after a line with
  the path of the temp file it was saved to. See
  [codemode images](docs/codemode.md#images).

- More of the OAuth library for MCP servers.
  `pipy_harness.native.mcp.oauth` now holds the authorization code flow (stored or dynamically registered
  client or a Client ID Metadata Document, PKCE, the `resource` parameter,
  the issuer check of RFC 9207, token exchange and refresh with recovery
  from rejected credentials), a provider that keeps one server's OAuth state
  in a store its caller supplies, the loopback callback server and the
  sign-in pages. See [the OAuth library](docs/mcp.md#the-oauth-library).
- The store for the OAuth credentials of MCP servers:
  `McpOAuthCredentialStore` keeps one entry per server name and URL in
  `mcp-auth.json` next to the user-level `mcp.json`, private to the user,
  and has the lock that keeps two processes from refreshing a server's
  tokens at the same time. See
  [the credentials file](docs/mcp.md#the-credentials-file).
- The auth provider for the connections of an OAuth MCP server:
  `McpServerAuthProvider` sends the stored access token,
  refreshes one that is about to expire or that the server rejected with a
  401, and reports that a sign-in is needed when it cannot. The HTTP
  transport hands a rejected request (401, or 403 asking for more scope) to
  its auth provider once and sends it again.
- Stored OAuth credentials on the connections of HTTP MCP servers, in a
  session and in `pipy mcp list`. A server without an `Authorization` header
  or `auth` is sent the access token stored for it in `mcp-auth.json`, which
  is refreshed shortly before it expires and when the server rejects it.
  A server that wants a sign-in pipy cannot answer from what is stored is in
  the new state `needs-auth`: calls fail with `MCP server "<name>" requires
  sign-in. Run /mcp to sign in.`, and the startup report, `/mcp` and `pipy
  mcp list` show `needs sign-in`. Such a server showed as `failed` with
  `MCP server requires authentication` before. See
  [sign-in with OAuth](docs/mcp.md#sign-in-with-oauth).
- `auth` in an MCP server entry: `"auth": {"provider": "<provider>"}` sends
  an HTTP MCP server the key a model request to that provider would use. The token
  is read for every request and never stored for the server, and the server
  never signs in with OAuth. When the server rejects it, the server shows as
  `needs sign-in` and calls fail with `MCP server "<name>" requires
  sign-in. Run /login <provider> to sign in.` The setting was accepted and
  unused before; such a server that answered 401 showed as `failed`. See
  [a provider's token](docs/mcp.md#a-providers-token).
- `pipy mcp login <server> [--timeout <seconds>]` signs in to an HTTP MCP
  server that uses OAuth: it prints the authorization URL, opens it in the
  browser and waits for the browser to come back to a port on this machine,
  or, in a terminal, for the redirect URL pasted from a browser that cannot
  reach it. A stored refresh token is tried before the browser, a server
  that asked for more scope gets the scopes granted so far as well, and the
  whole sign-in ends after the timeout (300 seconds by default). `pipy mcp
  logout <server>` deletes the stored credentials. See
  [log in and out](docs/mcp.md#log-in-and-out).
- The `/mcp` manager. In the terminal, `/mcp` now opens a manager instead
  of printing the status: it lists every MCP server with its state, exposure
  and source, the ones that need attention first, and follows them while
  they connect. A server's menu shows its transport, configuration file,
  state and whole error and offers what the state allows: `Sign in`,
  `Tools`, `Reconnect`, `Sign out`, `Exposure` (`codemode`, `deferred`,
  `direct`), `Disable` or `Enable`, and for a user-level server in a trusted
  project `Disable in this project` and `Enable in this project`, which
  write an override to the project's `mcp.json`. Enabling, disabling and
  reconnecting run in the background. `Sign in` and `/mcp login` show a
  sign-in screen with the authorization URL, Ctrl+X to copy it and an input
  for the redirect URL pasted from a browser that cannot reach this machine;
  `/mcp login` printed the URL as a notice and could not take a pasted URL
  before. Outside the terminal UI `/mcp` prints the status as before. See
  [the `/mcp` manager](docs/mcp.md#the-mcp-manager).
- Calls to MCP server tools have their own rows in the terminal: the title
  is `<server>/<tool>` in place of the pipy name, a collapsed result shows
  its first 5 lines counted after wrapping (a result is often one long line
  of JSON) with `... (<n> more lines, ctrl+o to expand)` and, for a
  shortened result, `Full output: <path>`; a running call shows its last
  progress line. A resumed session draws such calls the same way before the
  server connected, and when it never does. Before, these calls had the
  generic row: the pipy name as title and the first 10 lines of the result.
  See [how a call is shown](docs/mcp.md#how-a-call-is-shown).
- HTML exports show the calls to MCP server tools, and to tools that an
  extension's renderers draw, as the rows of the transcript: the call, and
  the result collapsed with a click to expand it. Before, such a call was
  shown as its raw arguments, or not at all next to assistant text, and its
  result as plain text. `/export` and `/share` use the loaded extensions'
  renderers; `pipy --export` draws only the MCP rows. See
  [export](docs/export-distribution.md#artifact-shape).
- Extension API: `api.register_mcp_server(name, config)` adds an MCP server
  for the session, with the shape of an `mcpServers` entry of `mcp.json`. A
  server registered while the extension loads connects with the session,
  one registered later at once; `api.unregister_mcp_server(name)` closes it
  and `api.get_mcp_servers()` lists every registration. A server of
  `mcp.json` with the same name wins, and `/mcp` lists the overridden
  registration. Enabling, disabling and changing the exposure of a
  registered server in `/mcp` last for the session. An invalid entry and a
  name another extension has raise `McpServerRegistrationError`. Hooks for
  the new `mcp_servers_change` event receive the registrations after every
  change (`McpServersChangeEvent`). With MCP turned off and no such hook, a
  registered server is reported once as an error of its extension, because
  nothing connects it. See [MCP servers](docs/extension-api.md#mcp-servers).
- Extension API: a tool can run other tools while it runs.
  `ctx.execute_tool(name, arguments)` runs a callable tool (the active
  `direct` tools and every `codemode` or `deferred` tool) through the same
  argument validation, `tool_call` and `tool_result` hooks and tool budget
  as a call the model made, and returns its `ToolResult`; a failure is a
  result with `is_error`, never an exception. `ctx.tools` lists what it can
  call. The calling tool's result keeps a bounded record of the calls as
  `nestedCalls`. Only a tool the model called can do this, not one that was
  itself called from a tool or a script. See
  [running other tools](docs/extension-api.md#running-other-tools).
- Extension API: `ExtensionTool(prepare_loadout=...)` lets a tool that
  orchestrates other tools change what the model sees while it is declared:
  the function gets the declared, callable and registered tools
  (`ToolLoadout`) and returns replacement descriptions and the declarations
  that requests leave out (`ToolLoadoutChanges`). `default_active=False`
  registers a tool without activating it. See
  [presenting the loadout](docs/extension-api.md#presenting-the-loadout).
- An extension that registers the `/mcp` command replaces the built-in MCP
  support for the session: `mcp.json` is not read, no server connects and
  `/mcp` is the extension's. pipy says so at startup and after `/reload`.
  An extension tool named `codemode` or `tool_search` replaces the built-in
  tool of that name; MCP activates it, and waits for servers before its
  calls, only when it declares `reaches_tools`. The `pipy mcp` commands
  keep using the built-in implementation. See
  [replace the built-in MCP support](docs/mcp.md#replace-the-built-in-mcp-support).
- Python SDK: `create_product_session` and `open_product_session` take
  `codemode=CodemodeOptions(...)`, `tool_search=True` and
  `mcp=McpOptions(...)`. A product session has the `codemode` tool, the
  `tool_search` tool and MCP servers only when it is created with them;
  without them it reads no `mcp.json` and connects to nothing, whatever the
  settings say. `CodemodeOptions` replaces the `codemode.mode` and
  `codemode.inlineBudget` settings for the session. `McpOptions` can replace
  the configuration loader, the transport factory, the credential store, the
  log path, the function that opens a sign-in URL, the function that saves a
  change to a server and the time the first prompt waits for servers; what it
  leaves out is what the `pipy` command does. The new example
  `docs/examples/sdk_codemode_mcp.py` runs a prompt with all three. See
  [Codemode, tool search and MCP](docs/sdk.md#codemode-tool-search-and-mcp).
- Extension API: `api.register_tool_renderer(resolver)` chooses how the
  calls to any tool are drawn, also of a tool that is not registered and of
  a built-in tool. `resolver(tool_name, next)` returns a `ToolRenderers`
  (new, with `render_call` and `render_result`) or `None`; `next()` is what
  the later resolvers and the tool itself would use. A transcript that is
  drawn again (resume, `/tree`, `/fork`) now asks the loaded extensions:
  stored calls to an extension tool get its renderers before the session's
  first request, where they had the generic row until then. See
  [tool rendering](docs/extension-api.md#tool-rendering).
- `/mcp login [server]` signs in to an OAuth MCP server from a session in
  the terminal: it shows the authorization URL, opens the browser, waits for
  it and connects the server; Escape cancels. `/mcp logout [server]` deletes
  the stored credentials. A session also notices a sign-in made outside it,
  for example by `pipy mcp login` that the agent ran through `bash`: at the
  start of the next turn it connects the server again, so that turn has the
  server's tools. Ending a session cancels a sign-in that is running. See
  [the `/mcp` command](docs/mcp.md#the-mcp-command) and
  [sign-in with OAuth](docs/mcp.md#sign-in-with-oauth).
- `oauth.clientRegistration: "cimd"` for an HTTP MCP server: pipy signs in
  with a Client ID Metadata Document under `oauth.clientMetadataBaseUrl`
  instead of registering a client, with a document and a redirect address of
  the MCP server alone when the authorization server does not name itself
  in its responses. A server that does not accept such documents fails the
  sign-in. `oauth.clientMetadataBaseUrl` must now be an `https` URL without
  query or fragment. The other `oauth` settings (`clientId`, `clientSecret`,
  `callbackPort`, `callbackUrl`, `clientName`, `scope`,
  `authServerMetadataUrl`) are described in one place. See
  [OAuth settings](docs/mcp.md#oauth-settings).
- HTTP MCP servers. A server configured with a `url` is connected over
  streamable HTTP with its `headers`, whose values may use `${NAME}` and
  `!command`, in a session and by `pipy mcp list`. A connect that fails with
  a network error or with status 408, 429 or 5xx other than 501 is made again
  after 250 ms and after one second; a resource read or listing is made once
  more after such a status, a tool call is not. When the server forgot the
  session (status 404), pipy starts a new one and makes the request once
  more, tool calls included. See
  [HTTP servers](docs/mcp.md#http-servers).
- MCP resources. When a connected server offers resources, the tools
  `list_mcp_resources`, `list_mcp_resource_templates` and `read_mcp_resource`
  exist, with the shapes Codex and OpenCode use. They reach every enabled
  server with resources whose exposure is not `hidden` and take the widest
  exposure among those servers, so they are declared to the model for a
  `direct` server and callable from codemode scripts otherwise. Listings are
  JSON without MCP App resources and icons; read text is shown as text and
  other binary content is saved to a temp file; scripts get the objects. A
  resource link in a tool result now names `read_mcp_resource` and the
  server. An image resource is a text placeholder for the model until tool
  results carry images. See [Use resources](docs/mcp.md#use-resources).
- `pipy mcp list` shows how many resources and URI templates a server
  offers (`resources: <n>, URI templates: <m>`, and `resources` and
  `resourceTemplates` with `--json`), for servers that declare the
  `resources` capability; resources for MCP Apps are not counted. A
  connection lists them when it connects and again when the server announces
  a change. See [MCP](docs/mcp.md#list).
- `/reload` reads `mcp.json` and the `builtin:mcp` setting again: it closes
  the MCP servers and starts the ones configured now, so a server that was
  removed is gone, a new one connects and a changed one runs with its new
  entry. The startup report is made again and the next prompt waits for
  servers with `direct` tools like a first prompt. A tool that `tool_search`
  loaded is declared again when its server has connected before the next
  prompt starts; the same holds for `/tree` to an entry that declares a tool
  of a server that is still connecting. A reload that keeps the previous
  extensions keeps the servers too. A server that connects or changes its
  tools while a reload is prepared no longer makes that reload fail. See
  [Reloading](docs/mcp.md#reloading).
- `/mcp` shows the MCP servers of a session: one line per server with its
  state, tool count and exposure, the whole error of a server that is not
  connected, and the errors of the `mcp.json` files. `/mcp reconnect
  [server]` connects a server again, which restarts a stdio server's
  process, and the terminal completes the action and the server name. The
  command waits for the servers that are still connecting; Escape ends the
  wait.
  Enabling, disabling and changing the exposure of a server in a session are
  built into the MCP manager, with the change saved to the `mcp.json` that
  defines or overrides the server, but nothing in a session reaches them
  until the `/mcp` manager exists. A prompt given on the command line or
  sent by an RPC client is not run as `/mcp`. See [MCP](docs/mcp.md#the-mcp-command).
- `pipy mcp add`, `pipy mcp remove` and `pipy mcp list` configure and check
  MCP servers from the shell, without starting a session. `add` writes a
  stdio or HTTP entry into the user-level `mcp.json`, or with `-l` into the
  project's, after checking it; `list` connects to every enabled server and
  prints state, tools and errors as text or with `--json`, exiting 1 when
  something is wrong. See
  [MCP](docs/mcp.md#the-pipy-mcp-commands).
- The system prompt lists the MCP servers whose tools are not declared to the
  model, in a section named `mcp_servers`: each enabled server with
  `codemode` or `deferred` tools, how its tools are reached, and one line
  from its `description` or, once connected, from its instructions. The
  section is written when a prompt starts and, when it changed, appended to
  the conversation without touching earlier messages or tool declarations.
  See [MCP](docs/mcp.md#the-servers-in-the-system-prompt).
- `before_agent_start` handlers can read and change the prompt sections of
  the coming run through `event.system_prompt_options.sections`: add a
  section, replace one of pipy's by name, or remove the MCP server list.
  Changed sections are recorded in the conversation like pipy's own. See the
  [extension API](docs/extension-api.md#prompt-sections).
- MCP servers turn on the tool that reaches their tools: `codemode` for a
  server with `codemode` exposure (the default) unless `autoEnableCodemode`
  is false in `mcp.json`, `tool_search` for one with `deferred` tools. This
  is decided from the configuration at startup. When neither tool is active
  pipy warns once that the MCP tools cannot be called. After startup one
  warning lists the errors of `mcp.json` and the servers that failed
  (`MCP servers need attention:`). `--no-mcp` turns MCP off for a run,
  `"extensions": ["-builtin:mcp"]` in the settings turns it off for good
  (`pipy config disable builtin mcp`), and `--no-extensions` now turns it off
  too unless `--extension builtin:mcp` is given. See
  [MCP](docs/mcp.md#control-tool-exposure).
- Tool model for MCP and tool reach: tool definitions can carry an exposure
  (`direct`, `model-only`, `codemode`, `deferred`, `hidden`), a namespace,
  annotations, an output schema and a reach function, and tool results can
  carry structured content for scripts. A definition can hold a schema pipy
  did not write (an MCP server's); it reaches the provider unchanged and its
  arguments are checked by a built-in validator for the common JSON Schema
  keywords. Existing tools are unchanged.
- Extension tools can declare that metadata: `ExtensionTool` takes `exposure`,
  `namespace`, `annotations`, `output_schema` and `reaches_tools`, and a
  `ToolResult` can carry `structured_content` and `is_error` (the model sees
  the content as an error, without the handler raising).
  `ctx.get_all_tools()` lists every registered tool with its exposure,
  namespace, annotations and reach function, so a permission hook can decide
  by the annotations. A tool registered with exposure `hidden` is never
  declared to the model.
  The built-in `codemode` tool declares which tools a script may reach.
- Codemode scripts can call extension tools. A tool's exposure now decides how
  it is reached: `direct` and `model-only` tools are declared to the model
  when registered, `codemode` and `deferred` tools are not declared by being
  registered (a direct model call to an undeclared one is an unknown tool;
  activating one by name declares it) and are callable from scripts whenever
  they are registered, `model-only` and `hidden` tools are never callable from
  scripts. Nested calls to extension tools pass argument validation and the
  `tool_call` and `tool_result` hooks and are recorded in the parent result
  like calls to built-ins.
- Codemode scripts receive structured results. A call to a tool that declares
  an output schema returns its structured content as a Python value, also when
  the result is an error that carries one; every other call returns the tool's
  text, and a failed, blocked or invalid call raises `ToolError` with the
  tool's error text (`Tool "<name>" failed` when there is none). One tool
  reply may be up to 16 MiB of JSON, so a large structured result reaches the
  script whole; a larger one raises `ToolError`.
- Tool declarations for codemode: a renderer that writes a tool's JSON Schema
  as Python type text, for example
  `tools.search(args: {"query": str, "limit"?: float}) -> list[str]`, with
  property descriptions and the constraints a type cannot express (`@integer`,
  `@minimum 1`, `@default 20`) on comment lines. Scripts read the declarations
  in `ALL_TOOLS` and from `describe_tool`, and the model reads them in the
  `codemode` tool description.
- Tool search core: a tokenizer (camelCase and punctuation splits, stop
  words, folded plurals), the search text of a tool (name, description, schema
  descriptions and property names, namespace) and an Okapi BM25 ranker.
  `search_tools` in codemode scripts uses it; the `tool_search` tool follows.
- `tool_search`, an optional built-in tool that finds tools the model has not
  been given and loads them. It is registered inactive; enable it with
  `"defaultTools": ["+tool_search"]` or `--tools +tool_search`. It ranks the
  registered tools with exposure `codemode` or `deferred` that are not
  declared yet and activates the matches, so the next model request declares
  them. Loaded tools are recorded in the session like other tool changes and
  stay declared on that branch through `/tree`. Scripts cannot call it. See
  [tool search](docs/mcp.md#tool-search).
- `--tools` and `--exclude-tools` entries may be patterns in which `*` matches
  any characters (`--exclude-tools 'ext_*'`); `+name`/`-name` entries still
  take exact names. A `--tools` list of plain names now keeps MCP tools
  (`mcp__<server>__<tool>` and the resource tools) registered for codemode
  scripts and `tool_search` without declaring them; once an entry starts with
  `mcp__` the list filters them like other tools. `--exclude-tools 'mcp__*'`
  and `--no-tools` remove them. See
  [tool options](docs/usage.md#tool-options).
- Codemode scripts can find the tools they may call. `ALL_TOOLS` lists every
  callable tool as `{"name", "description"}` with the tool's declaration,
  `search_tools(query, limit=8, namespace=None)` ranks them, `describe_tool(name)`
  returns one tool's description and declaration, and
  `describe_namespace(name)` returns a namespace's description, instructions
  and tools. A tool is `tools.<identifier>` (characters an identifier cannot
  hold become `_`, a Python keyword gets a trailing `_`) and also
  `tools["<name>"]`, so a tool whose name starts with `_` or is not an
  identifier is now callable. The helpers run no tool and add no nested call.
  The message for a tool that does not exist changed: it reads
  `tools.<name> does not exist.`, names close matches (also ones that differ
  only in case or punctuation, or that contain the name) and points to
  `ALL_TOOLS` and `search_tools`. `ALL_TOOLS` and that message list tools in
  registration order, no longer alphabetically.
- `tool_result` hooks see a result's structured content
  (`ToolResultEvent.structured_content`) and decide it together with the
  content: `ToolResultTransform` takes an optional `structured_content`, and
  a transform without one drops the result's structured content, which may no
  longer match the replaced content.
- The `codemode` tool description now tells the model which tools a script
  can call. It explains what a call returns (a string, or a structured value
  when the tool's declaration says so), names `ALL_TOOLS`, `search_tools`,
  `describe_tool` and `describe_namespace` as the way to find unlisted tools,
  and lists callable tools under `Nested tools:`, grouped by namespace, each
  with its description, prompt guidelines and declaration. The listing has a
  budget of 3000 estimated tokens, the new `codemode.inlineBudget` setting;
  `deferred` tools are never listed, so the description stays the same while
  such tools register. The fixed sentence `Callable tools: read, ls, grep,
  find, write, edit, bash.` is gone.
- New setting `codemode.mode`. With `on` (default), every declared tool that
  scripts can call says so in its own description
  (``Codemode: `tools.read(args)` resolves to a string.``) and `codemode`
  lists the tools that are not declared by being registered. With `only`,
  `codemode` lists every callable tool and requests leave out the
  declarations of active built-in and extension tools, which stay callable
  from scripts; the system prompt then lists only the declared tools, and the
  hidden tools' guidelines appear in the `codemode` description.
  `describe_tool` and `ALL_TOOLS` carry a tool's prompt guidelines too. Both
  settings are read at session start and on `/reload`.

- MCP client library: `pipy_harness.native.mcp`
  holds the protocol client (handshake, requests with timeouts, progress and
  cancellation, paginated lists, tool calls and resource reads), the stdio
  and streamable HTTP transports, validation, loading and editing of
  `mcp.json` (user-level and trusted-project files, project overrides,
  exposure rules), and OAuth discovery. See
  [MCP](docs/mcp.md#configure-servers) for the file format and
  [the library](docs/mcp.md#what-exists-as-a-library) for the modules.
- MCP server connections: one connection per configured stdio server with
  the states `connecting`,
  `connected`, `disconnected`, `failed` and `closed`, a shared connect for
  concurrent callers, a reconnect on the next call after the server dropped,
  the tool list read again on `notifications/tools/list_changed`, and the
  end of the server's stderr in the error. `env` values resolve `${NAME}`
  and `!command`, a leading `~` in `command`, `args` and `cwd` is the home
  directory, and a relative `cwd` is relative to the session directory.
  Server log messages go to `mcp.log` in the config home, renamed to
  `mcp.log.1` above 5 MB. See
  [server connections](docs/mcp.md#server-connections).
- MCP server tools: a server's tool becomes a pipy tool named `mcp__<server>__<tool>` (other
  characters as `_`, a hash suffix for names over 64 characters and for
  tools whose names would collide) in the namespace `mcp__<server>`, with the
  server's schema, description and annotation hints. Scripts get the whole
  result, `{content, structuredContent?, isError?}`, and the tool declares
  that type. The model gets the text: resource links and binary resources as
  one-line notes (binary data is saved to a temp file), and text over 20 KB
  as its first and last 10 KB with the full text in a file readable by its
  owner only. Progress notifications become live output. See
  [server tools](docs/mcp.md#server-tools).
- MCP servers in a session. pipy reads `mcp.json` from the config home and,
  for a trusted project, `.pipy/mcp.json`, and starts connecting every
  enabled stdio server when a session starts, without waiting for them. A
  connected server's tools are registered as `mcp__<server>__<tool>` with the
  exposure the config gives them: `direct` tools are declared to the model,
  `codemode` (the default) and `deferred` tools are called from codemode
  scripts or loaded by `tool_search`. Calls pass the `tool_call` and `tool_result` hooks, and
  `ctx.get_all_tools()` reports the tools with their exposure, namespace and
  annotation hints. A changed tool list adds and removes tools while the
  session runs, `--tools` and `--exclude-tools` apply to them, `/reload`
  keeps them, and the session's end closes every server. `.pipy/mcp.json`
  now counts as a project resource that needs a trust decision.
  See [MCP](docs/mcp.md#quick-setup).
- Waiting for MCP servers that are still connecting. The first prompt of a
  session waits up to 10 seconds for servers with `direct` tools, so its
  first request declares them, and then says `MCP servers are still
  connecting; their tools become available once connected.` A codemode
  script waits for the servers its source names, or for every server when it
  uses `search_tools`, `describe_namespace`, `describe_tool` or `ALL_TOOLS`;
  `tool_search` waits for every server; a call to an MCP tool waits for its
  own server. Escape or an abort ends a wait and cancels the call. An
  extension tool gets the same wait by declaring `reaches_tools`. See
  [MCP](docs/mcp.md#waiting-for-servers).
- `just mcp-conformance` runs the official MCP client conformance suite
  (`@modelcontextprotocol/conformance@0.2.0-alpha.11`, protocol versions
  `2025-03-26`, `2025-06-18` and `2025-11-25`) against pipy's MCP client and
  compares every check with a committed baseline. All scenarios pass except
  the three that Pi's baseline lists as well (elicitation, `auth/basic-cimd`,
  and the simulated user of `auth/scope-retry-limit`). The recipe is manual:
  it needs Node's `npx` and the network. See
  [MCP conformance](docs/mcp.md#conformance).
- `quietStartup: "header"` keeps startup version and key hints while hiding
  details and resource listings. `--verbose` restores the full display.
- Codemode scripts can keep small JSON values between calls, as Pi's
  scripts do: `store(key, value)` keeps a value, `load(key)` reads it back
  (or `None`), and `store(key, None)` deletes it. A script that succeeds,
  also one that ends early with `sys.exit()`, appends its writes to the
  session as a `codemode-store` custom entry; a failed script keeps none.
  `load()` reads the entries on the current branch, so values follow
  resume, `/tree` and `/fork`. A value may have 256 Ki characters of JSON
  and the store 1 Mi characters in all. The codemode tool description names
  the two globals. See
  [keeping values between scripts](docs/codemode.md#keeping-values-between-scripts).

### Changed

- The built-in `read` tool processes an image file as Pi's `read` does when
  Pillow (the `images` extra) is installed: a BMP is converted to PNG and an
  image over 2000 x 2000 pixels or 4.5 MB of base64 is resized, with Pi's
  hint lines (`[Image converted from image/bmp to image/png.]`, `[Image:
  original WxH, displayed at wxh. ...]`) after `Read image file [<type>]`, in
  direct use and for `image(tools.read(...))` in a script. Before, such an
  image was omitted with `[Image omitted: ...]` even with Pillow. `read`
  follows `images.autoResize`: off, a PNG, JPEG, GIF or WebP file is attached
  as it is and a BMP is still converted. Without Pillow nothing changes: a
  fitting PNG, JPEG, GIF or WebP is attached and a larger image or a BMP gets
  Pi's omission text. See [codemode](docs/codemode.md).
- `search_tools(query, limit=8.0)` in a codemode script is accepted as
  `limit=8`, as Pi's `Number.isInteger` accepts it; `2.5`, `inf`, `nan`,
  `True` and strings still fail with `search_tools() limit must be a positive
  integer`.

- JSON and RPC tool events follow Pi's documented contract (`docs/json.md`):
  `tool_execution_end.result` and `tool_execution_update.partialResult` are
  now `{content, details}` objects instead of strings. `result.content` has
  the result's text and image blocks, as in the `toolResult` message,
  `result.details` the result's details when it has them, and
  `result.structuredContent` the tool's machine-readable output when it gave
  one. `tool_execution_end` carries `durationMs`, how long the tool itself
  ran (Pi times `execute()` alone, without the hooks), for nested calls
  (`parentToolCallId`) too; it is absent when the tool never started. A
  codemode call's `nestedCalls` record moved from a top-level `details` field
  of `tool_execution_end` into `result.details`. Clients that read `result`
  or `partialResult` as a string must read `content[].text` instead. See
  [automation and RPC](docs/automation-rpc.md).
- An MCP tool's progress is a partial result `{content: [{type: "text",
  text}], details: {server, tool}}` that replaces the previous one, as in Pi;
  it was a `"<text>\n"` chunk. `bash` output updates are
  `{content: [{type: "text", text: <chunk>}], details: {}}`, each chunk
  continuing the text before it. The terminal row is unchanged (progress
  lines are appended, plan DEV-18).
- `ctx.execute_tool(..., on_update=)` gives the callback a `ToolResult` per
  partial result (Pi `onUpdate`) instead of a text chunk: the MCP progress
  text with `details={server, tool}`, or the next chunk of `bash` output.
- An extension tool's input schema is now held to the rules of an MCP
  server's tool (`schema_mode="foreign"`) instead of pipy's strict subset, as
  Pi accepts any TypeBox schema: `number`, `null`, unions and `$ref` no longer
  disable the extension with `invalid_tool`. Arguments are converted and
  checked as an MCP tool's are; properties the schema does not declare are
  kept unless `additionalProperties` forbids them.
- When two extensions register the same tool name, the one that loaded first
  keeps it and the other extension stays enabled with its other
  contributions, as in Pi's `getAllRegisteredTools`; it was disabled with
  `duplicate_tool`, which is gone. This holds while the session runs too: a
  later-loaded extension's `register_tool` of that name is left out silently
  (it raised `ExtensionCapabilityError`), an earlier-loaded one's takes the
  name over.
- `api.register_tool_renderer` works while the session runs the extension
  (from `session_start`, a command, a hook or a tool), as Pi allows; it
  raised once loading had finished. The resolver joins its extension's other
  resolvers in load order and is asked for rows drawn from then on.
- MCP: another session in the same run (`/new`, `/resume`, `/fork`,
  `/clone`, `/import`, and the RPC and SDK `new_session`, `switch_session`,
  `fork`, `clone`) closes the MCP servers and starts them again from the
  `mcp.json` files, as Pi's MCP extension does on `session_shutdown` and
  `session_start`. The startup report and the first prompt's wait apply
  again; tools `tool_search` loaded and session-only `/mcp` changes to
  extension-registered servers do not carry over.
- MCP: the startup report and the report of a server an extension
  registered later are shown while the session waits for input, in the
  terminal editor (also behind the `/mcp` manager) and as an RPC `notify`
  request while no command runs, instead of with the next prompt.
- Print and JSON mode have no UI, as in Pi: the notices of extensions and of
  MCP (`ctx.ui.notify`, the status and messages of `/mcp`, the MCP startup
  report) are dropped there instead of written to stderr. An extension
  command that a prompt ran and that raised is Pi's extension error with the
  exception's text: `Extension error (command:<name>): <message>` on stderr
  in print and JSON mode, an `extension_error` object (`extensionPath`,
  `event`, `error`) on stdout in RPC mode; before it was `pipy: extension
  command /<name> failed (<error type>)` on stderr in all three. The report
  of an extension-registered MCP server that nothing connects is such an
  error too (event `register_mcp_server`). See
  [Extension errors](docs/automation-rpc.md#extension-errors).
- The prompt of `--print`, `--mode json` and an RPC `prompt` reaches the
  `input` hooks before skill and template expansion, as in Pi, so a hook
  sees `/review x` and may turn text into a template invocation; the
  session then stores the text the hooks left. A prompt template named like
  a built-in command of the interactive session (`/model`, `/tree`, ...) is
  expanded in such a prompt.
- RPC `steer` and `follow_up` whose text names an extension command (also
  `/mcp`) fail with Pi's `Extension command "/<name>" cannot be queued. Use
  prompt() or execute the command when not streaming.`; a skill command or
  prompt template in them, and in a `prompt` queued behind a run, is
  expanded when it is queued. A `prompt` that names an extension command
  during a run runs it at once and is answered `handled` (a failure is an
  `extension_error`).
- RPC `get_commands` lists the extension commands (with `/mcp`), prompt
  templates (with pipy's custom commands) and skills (`skill:<name>`); it
  answered an empty list before.
- SDK: `ProductSession.submit()` handles its text as Pi's SDK
  `session.prompt()` does: an extension command (also `/mcp`, so
  `McpOptions.open_url` is reached by `/mcp login`) runs and starts no run,
  the `input` hooks may change or handle the text, and skill commands and
  prompt templates are expanded. Built-in commands of the interactive
  session and `!` stay text for the model. Before, `submit()` sent every
  text to the model unchanged.
- MCP: a screen of the `/mcp` manager that is taller than the terminal
  shows a server's details and error, a status message or the
  authorization URL through a window that PageUp and PageDown
  (`tui.select.pageUp`/`pageDown`) scroll, with a line such as
  `… lines 1-9 of 26, pageup/pagedown to scroll`. Before, the text was cut
  short and the rest could not be read.
- MCP: the authorization URL on the `/mcp` sign-in screen and a new
  `Cmd+click to open` hint (`Ctrl+click` outside macOS) are OSC 8
  hyperlinks to the URL, as Pi's `AuthUrlComponent` draws them, so a
  terminal that supports links opens a wrapped URL on a click.
- Codemode: a codemode row shows the script's output as Pi's codemode
  renderer does: without the `Script completed`/`Wall time`/`Output:`
  header, collapsed to the first five wrapped lines with `... (N more
  lines, ctrl+o to expand)`, and `Full output: <path>` when the output was
  spilled to a file. Before, codemode had the generic result preview.
- Export: the HTML page shows the nested calls of a tool result (a codemode
  script's calls) as Pi's page does: `Nested calls: <n>`, and on a click one
  line per call with its status, arguments, duration and error.
- `ToolRenderContext.show_images` is the `terminal.showImages` setting, as
  Pi's `showImages`; it was always false. A change of the setting draws the
  rows of extension renderers again.
- An HTTP MCP server that redirects to another host or port is followed, as
  in Pi. The OAuth or provider token and a configured `Authorization`,
  `Proxy-Authorization`, `Cookie` or `Host` header are not sent to the other
  origin; other configured headers are. Before, such a redirect failed with
  the redirect's status.
- An HTTP MCP server may answer with a JSON body of any size. The 16 MiB
  limit now applies to one event of an event stream, as in Pi; a larger
  JSON answer failed with `MCP HTTP message exceeds <n> bytes` before.
- A server's changed tool list is read again at once, also while the server
  is slow to answer a listing of its resources (and the other way round).
  Before, the two were read one after the other.
- MCP server URLs and OAuth URLs are read as Pi reads them: shortened and
  hex or decimal IPv4 hosts (`http://127.1:8080/mcp`), percent-escapes in
  the host, and missing or extra slashes and backslashes after the scheme
  are accepted, where they were configuration errors before. `127.1` and
  the other spellings of `127.0.0.1` count as loopback hosts.
- An `mcp.json` with bytes that are not UTF-8 inside a string loads, with
  replacement characters there, as in Pi; the whole file was rejected
  before.
- `pipy mcp add --oauth-callback-port` and `pipy mcp login --timeout` read
  their number as Pi does with JavaScript's `Number()`, so `0x50`, `0o17`,
  `0b1` and `1e3` are numbers.
- An MCP server with `"auth": {"provider": "<provider>"}` is also sent the
  `openai-codex` login, the key given with `--api-key` (when the provider is
  that of the model the session starts with) and the `apiKey` that
  `models.json` configures for the provider, as a model request to that
  provider would use them; these sources sent no token before.
- An MCP server with `"auth": {"provider": "<provider>"}` is sent a stored
  login refreshed first when it expires within five minutes, for every
  provider Pi refreshes: `anthropic` and `openai-codex` logins in
  `auth.json` are refreshed and saved under the lock of `auth.json`, and a
  provider an extension registered is refreshed through its
  `oauth.refresh_token` and sent its `oauth.get_api_key` token. Before,
  such logins were sent as stored, expired or not. The stored login of a
  provider without an OAuth sign-in is no token, as in Pi.
- OAuth credentials that an older Pi stored in `mcp-auth.json` under the
  server URL alone are used: the first server with that URL takes them
  over, and `/mcp logout` deletes them. Before, they were ignored.
- `--tools ''` disables every tool, MCP tools included, as `--no-tools`
  does; before, an empty list was the same as no list.
- `--no-tools` and `--no-builtin-tools` only empty the default selection,
  as in Pi: `pipy --no-tools --tools tool_search` declares `tool_search`,
  `--no-builtin-tools --tools read` declares `read`, and
  `--no-builtin-tools --tools +read` activates `read` and keeps the
  extension tools. Under `--no-builtin-tools` the built-in tools stay
  registered (an extension can select one), and `codemode` and
  `tool_search` stay available for MCP.
- `codemode` and `tool_search` are the built-in extensions
  `builtin:codemode` and `builtin:tool-search`, as in Pi:
  `"extensions": ["-builtin:tool-search"]`, `pipy config disable builtin
  codemode` and `--no-extensions` remove the tools, `--extension
  builtin:<name>` loads one for a run, and `/reload` reads the entries again.
- A tool that `tool_search` loaded is no longer declared again on its own
  when its server is disabled and enabled again, or stops offering it and
  offers it again; it has to be loaded again, as in Pi.
- `api.register_tool` works while the session runs the extension, as Pi's
  `registerTool` does: a command can add a tool or register one of its
  tools again, with `exposure="hidden"` to withdraw it, and the next request
  has the change. Before, registration closed when `activate(api)`
  returned, and a withdrawal needed `/reload`. A name another extension
  registered, a reserved name, and an `api` kept from before a `/reload` or
  after the session ended raise `ExtensionCapabilityError`. See
  [Withdrawing a tool](docs/extension-api.md#extension-tool-metadata).

- A tool renderer resolver can call and wrap what `next()` gives for a
  built-in or MCP tool, as Pi's renderers can be: its `render_call(ctx)`
  and `render_result(ctx)` now return pipy's own lines of the row instead
  of being `None`. See [Tool rendering](docs/extension-api.md#tool-rendering).

- A tool's `prepare_loadout` function runs once for each new set of active
  and registered tools, and pipy keeps its result, as Pi does: the
  descriptions, the hidden declarations and the system prompt's tool list
  come from the same call. Before, pipy called it every time it read the
  declarations, several times per turn. See
  [Presenting the loadout](docs/extension-api.md#presenting-the-loadout).

- `event.system_prompt` of a `before_agent_start` handler is rendered from
  the sections whenever it is read, as Pi's getter is, so a handler sees its
  own section changes too; before, it was the text taken when the handler
  was called. See [the prompt and its sections](docs/extension-api.md#prompt-sections).

- `tool_call` hooks run after argument validation, as in Pi: a call whose
  arguments do not fit the tool's schema gets the validation error and
  reaches no `tool_call` or `tool_result` hook (before, the hooks saw the
  raw arguments and the tool rejected them afterwards). `event.input` is the
  validated arguments, and a hook that changes it in place changes what the
  tool runs with; before, changes were ignored. The transcript keeps the
  arguments the model sent. `ToolCallEvent` gains `tool_call_id` and
  `parent_tool_call_id`, so a hook can tell a codemode script's call
  (`<parent id>/<n>`) and its calling tool. `dispatch_tool_call_hooks` takes
  `tool_call_id` (and `parent_tool_call_id`). See
  [Call hooks](docs/extension-api.md#extension-tool-metadata).
- A `tool_result` hook is shown the whole result and may change all of it,
  as in Pi: `ToolResultEvent` gains `blocks` (the text and image blocks of a
  result with images), `details`, `input`, `tool_call_id` and
  `parent_tool_call_id`, and `ToolResultTransform` gains `blocks`,
  `is_error` and `details`; its `content` is now optional. A transform's
  `content` replaces the whole content, images included, so `content=""`
  removes the image of an image-only result (before, images were kept
  whenever the text stayed the same). `dispatch_tool_result_hooks` takes the
  new fields and returns `None` when no hook changed the result. See
  [Result hooks](docs/extension-api.md#extension-tool-metadata).
- Arguments of MCP tools, `tool_search` and other tools with a foreign schema
  are converted before validation as Pi converts them: an optional argument
  sent as `null` is dropped when its schema does not allow `null`, and
  primitives are converted to the type the schema asks for (`"5"` to `5`,
  `"true"` to `true`, a number to a string, `null` to `0`, `false` or `""`).
  Before, such arguments were refused. See
  [MCP tools](docs/mcp.md).
- The arguments of such tools are now checked for the JSON Schema keywords
  and formats Pi checks: `multipleOf`, `uniqueItems`, `contains`,
  `minContains`, `maxContains`, `additionalItems`, `minProperties`,
  `maxProperties`, `propertyNames`, `patternProperties`, `dependentRequired`,
  `dependentSchemas`, `dependencies`, `not`, `if`/`then`/`else`, `oneOf` as
  exactly one match, and `format` (dates, times, e-mail addresses, IP
  addresses, URIs, UUIDs and more, as Pi's TypeBox checks them). Before,
  these were left to the server.
- The prompt of `--print` and `--mode json` and an RPC `prompt` are handled
  as Pi's `prompt` handles them. A text that names an extension command runs
  it and starts no run; `/mcp` is such a command. `/skill:<name>` and prompt
  templates are expanded. Everything else
  goes to the model as it stands. Before, print and JSON mode read the
  prompt as a typed line, so the built-in commands (`/model`, `/exit`, ...)
  and the `!` shortcut ran there and an unknown `/name` ended with a notice
  and no answer, while an RPC prompt went to the model without any of this.
  The RPC `prompt` response now carries `data.disposition` (`started`,
  `queued` or `handled`), `steer` and `follow_up` answer `queued`, and JSON
  mode writes no `agent_settled` for a prompt that started no run. See
  [Commands in a prompt](docs/automation-rpc.md#commands-in-a-prompt).
- RPC mode sends notices to the client as `extension_ui_request` objects
  with `method: "notify"` instead of writing them to stderr: an extension's
  `ctx.ui.notify`, the status and messages of `/mcp` and the MCP startup
  report. `/mcp` asks an RPC client to choose a server with a
  `select` request, and `/mcp login` now works there: it sends the
  authorization URL, opens the browser and asks for the pasted redirect URL
  with an `input` request. `extension_ui_response` lines are no longer
  ignored. See
  [the channel](docs/automation-rpc.md#extension-ui-requestresponse-channel).
- The tools a codemode script can call are fixed when the script starts, from
  the tools registered and active at that moment, instead of from the request
  that declared `codemode`. A script therefore also reaches an extension tool
  that replaces a built-in, and a selection made by a `tool_call` hook on the
  `codemode` call applies to that script. An extension tool registered with
  exposure `codemode` or `deferred` is no longer declared to the model unless
  it is activated by name.
- Python codemode guidance now includes an executable small-file read/filter
  example, explains direct string processing and recommends filtering before
  emitting a compact answer. This guides model behavior without enforcing a
  one-script limit or changing tool authority, retries or output budgets.
- `ctx.execute_tool` returns a `ToolCallOutcome`, Pi's outcome object: the
  call (`tool_call.id`, `name`, `arguments`), the `result`, `is_error` and
  `duration_ms`. It returned the result alone, without its images. A
  `ToolResult` can now hold images as `blocks` of `TextContent` and
  `ImageContent` (exported from `pipy_harness.extensions`), so a tool can
  return the screenshot of an MCP tool it called. See
  [running other tools](docs/extension-api.md#running-other-tools).
- Nested tool calls work as in Pi at every depth: a tool called through
  `ctx.execute_tool` or from a codemode script can run tools itself, also
  itself, and its calls are part of the record of the tool the model
  called, with ids `<calling id>/<n>`. Calls an extension tool makes from
  several threads run at the same time instead of one after the other; the
  session thread runs their validation and handlers, and each counts
  against the tool budget from the moment it is admitted. A handler now
  runs on a worker thread also in a session that cannot be interrupted, so
  calls from threads it starts are served there too instead of refused.
  When the tool the model called returns, its nested calls that still run
  are cancelled. See
  [running other tools](docs/extension-api.md#running-other-tools).
- `ctx.execute_tool` takes Pi's options: `signal` (a `threading.Event`)
  cancels one nested call, by default with the calling tool's own signal,
  now `ctx.signal`; `on_update` receives the live output of the nested tool
  (`ctx.executeTool(name, args, {"signal": ..., "onUpdate": ...})`). Nested
  calls now also emit their live output, such as an MCP server's progress
  or a `bash` command's output, as `tool_execution_update` events with
  `parentToolCallId` in JSON and RPC mode; it was dropped.
- A codemode script can run tool calls at the same time, as Pi's scripts do
  with `Promise.all`: `tools.<name>.submit(args)` starts a call and returns
  at once, and its `.result()` waits for it and returns or raises what
  `tools.<name>(args)` would. The calls start in the order the script
  submits them, so their ids, the tool budget, the hooks and the record
  follow that order; a call still running when the script ends is
  cancelled. At most 16 calls of a script wait for their result at once.
  The record of nested calls (`nestedCalls`) now lists every tool's calls in
  the order they began instead of the order they ended, and a record with
  an unfinished call says `complete: false`. The codemode guideline now
  names `submit()` for independent calls. See
  [calls at the same time](docs/codemode.md#calls-at-the-same-time).

### Fixed

- Closing an HTTP MCP server, a request timeout and a cancelled call end a
  request that is still connecting or in its TLS handshake at once. Before,
  its thread and socket stayed for up to 30 seconds.
- Signing in to an MCP server works when the authorization server answers a
  client registration or a token request with a 307 or 308 redirect: the
  request is sent again where it moved, as in Pi. Before, it failed with the
  redirect's status.
- Answers of an authorization server that are compressed with gzip or
  deflate are read. Before, such metadata, registration and token answers
  failed as invalid JSON.
- Signing in to an MCP server whose configured URL has a non-ASCII or
  otherwise unencoded path character (`https://example.com/café/mcp`) works
  when the server's protected resource metadata writes that path
  percent-encoded. Before, the sign-in stopped with `Protected resource ...
  does not match MCP server ...`.
- A codemode script may emit Pi's 16,777,216 characters of output, text and
  image data together, or 100,000 `text()`, `image()` and print calls; longer
  output is cut to the result's budget and saved whole to the full-output
  file. Before, a script whose text passed 1 MiB, or one line of output
  passed 1 MiB, failed. Past the limits the script fails with Pi's message.

- A tool whose structured result is `null` now gives a codemode script
  `None`, also for a failed result, as Pi does; before, the script received
  the tool's text or a `ToolError`. A result without structured content is
  marked with the new `NO_STRUCTURED_CONTENT` (from
  `pipy_harness.extensions`), which is now the default of
  `ToolResult.structured_content` and `ToolResultTransform.structured_content`
  and what a `tool_result` handler sees in `ToolResultEvent` when there is
  none; `None` there means `null`.

- Compaction and branch summaries retry eligible failures from every provider and
  show dedicated retry countdowns and bounded JSON/RPC status events. Private
  summary content, usage and provider failure text remain suppressed. Generic
  abort/Escape cancels them; abort_retry continues to target ordinary retries.

- The footer restores context usage from the active branch after resume or branch
  changes and estimates trailing message characters separately. Failed/aborted
  usage no longer anchors the meter, and model changes use the current window.
  Compacted contexts keep a conservative full estimate including system and
  summary state once; session token and cost totals stay unchanged.

- Ordinary retries preserve every failed partial assistant in durable history and
  expose per-attempt message/turn/agent boundaries. SDK results and RPC claims
  settle once per accepted prompt; cancelling backoff retains the last error
  without an extra aborted message or `Operation aborted` row. Active-attempt
  cancellation still preserves its aborted partial. Failed messages remain
  excluded from provider replay, and retry countdowns avoid duplicate error rows.

- Stopped partial tool calls now save recoverable JSON argument values, matching
  Pi's streaming parser for finite values. Ordinary call validation is unchanged;
  unrecoverable or non-finite stopped arguments become `{}`. Existing saved
  entries are never rewritten.
- Interrupted tool execution now settles all paired results and records an empty
  aborted assistant, without another provider request. Private compaction and
  branch summaries include labelled unfinished stopped text while excluding its
  thinking and unexecuted calls; ordinary requests still skip stopped messages.

- Live stopped provider answers now show their partial output followed by
  `Error: …` or `Operation aborted`. Responses without tool calls match resumed
  history. Stopped partial tool calls now appear as failed rows live and on
  resume, without executing them or adding synthetic tool results to history. Steering, local-command and provider cancellations show
  the abort marker too. Terminal provider errors replace the generic failure
  diagnostic; retry notices, saved entries and continuation are unchanged.

- Oversized compaction summary requests now recover through budget-admitted
  incomplete excerpts and bounded accepted summary text. A later fitting prompt
  can continue without `/new` after huge pasted text, tool arguments or aggregate
  history pressure. The notice and durable summary disclose omitted information;
  original transcript entries remain intact. Oversized new input still refuses,
  and cancellation, stale work and generation failure publish no compaction.

- Codemode preserves the original canonical pipeline exception when secondary
  parent evidence, completion events or release-status publication fail. Cleanup
  closes the nested service and releases its local reservation with child counters
  retained; evidence/status failures without an active exception still propagate.

- Provider errors saying "Selected model is at capacity" now use the existing
  bounded retry policy; quota and billing exhaustion remain non-retryable.
- Compaction records `tokensBefore` as Pi's context-token estimate instead of
  the byte size of the dropped history, so `Compacted from N tokens` matches
  the footer's context figure. Existing session entries keep their old value.
- The terminal shows Pi's `Compacting context... (escape to cancel)` loader
  during manual `/compact` and `Auto-compacting...` during automatic
  compaction; previously nothing was shown while the summary ran.

- SIGTERM and SIGHUP end pipy like an exit. Until now either signal ended
  the process at once: a terminal session left the terminal in raw mode, and
  an MCP server process that does not exit when its stdin closes was left
  running without a parent. The command is now unwound as for any other
  exit, so the terminal is restored and the servers get their close
  sequence, and pipy exits with status 143 or 129, in every mode and for
  `pipy mcp`. In RPC mode the signal aborts the run in flight instead of
  waiting for it. The exit hook for server processes that are still running
  when pipy exits now sends SIGKILL to a server that is not gone when its
  close time is over, and waits for it; it sent SIGTERM only. See
  [when pipy ends](docs/mcp.md#when-pipy-ends).
- The test suite no longer leaves fake MCP server processes behind. A test
  that failed, or a run that was killed, could leave a scripted server that
  ignores the end of its stdin running for good. The fake server now ends
  itself five minutes after its parent process ended, the PTY tests end the
  servers of a session they had to kill, and a module whose tests leave a
  fake server running fails with the command line of the process.
- Closing a stdio MCP server now also ends a child in the server's process
  group that keeps the server's stdout or stderr open and ignores SIGTERM.
  The close used to end as soon as the server exited, so such a child was
  sent one SIGTERM and kept running; now the group gets SIGTERM and then
  SIGKILL until the pipes close, as with Pi. See
  [when pipy ends](docs/mcp.md#when-pipy-ends).
- An extension tool, command or shortcut handler written as `async def` now
  runs, as Pi awaits them. A tool returned the text of the unstarted
  coroutine as its successful result, also when another tool called it, and
  a command or shortcut did nothing. See
  [tools](docs/extension-api.md#tools).

- Documentation builds and previews exclude local audit files and parity-loop
  run bundles before Zensical reads them. Strict builds validate references,
  links and anchors, preserve ordinary untracked documentation, and replace
  generated output so stale scratch artifacts cannot survive a successful build.

### Documentation

- The MCP parity plan, its acceptance note and the backlog record that
  the final goal check (plan section 7, Q17) found MCP and codemode tool
  reach at parity with Pi in all six areas, with no finding, and that the
  owner approved the merge to `main`. The row counts are unchanged; the
  live evidence and the follow-ons stay in the backlog. See the
  [acceptance note](docs/acceptance/2026-10-13-mcp-parity.md).
- The MCP parity plan, its acceptance note and the backlog now hold the
  goal-check tracks L and N and the owner decisions of 2026-10-14: no
  default OAuth Client ID Metadata Document (dynamic client registration
  stays the default, CIMD is opt-in through `oauth.clientMetadataBaseUrl`),
  stdio servers on Windows, the Radius offer after a login and codemode
  `models.*` outside the parity goal, inline terminal images in scope, and
  Pillow as the optional `images` extra.
- The [MCP page](docs/mcp.md) is in the order a user needs it: quick setup,
  configuration, migrating from another client, `/mcp` and the other ways
  to look after servers in a session, the `pipy mcp` commands, OAuth, tool
  exposure, tool search, resources, permissions, extensions and the SDK,
  then the reference sections. New in it: a table for taking a
  configuration over from Claude, Cursor, VS Code, Codex, OpenCode and Pi,
  a list for diagnosing a server that does not connect, an introduction to
  signing in with OAuth, a `toolExposure` example, and a list of what pipy
  does not support. The MCP commands in the [CLI reference](docs/usage.md)
  now list `login` and `logout`.

- The MCP feature has an
  [acceptance note](docs/acceptance/2026-10-13-mcp-parity.md): for each of
  the 292 behaviours of the
  [parity plan](docs/specs/2026-10-12-mcp-parity-plan.md) it names the tests
  that pin it and where pipy differs from Pi. All are closed, 127 of them
  with a recorded limit or deviation. The plan lists every recorded
  difference from Pi (section 3.1) and the result (section 3.2); the
  [backlog](docs/backlog.md) says what is open, which is live use with a
  real server and model.

- The MCP parity plan records the owner's decision on the second goal
  check (section 7, Q11): the findings its triage neither fixes nor
  refutes are accepted as the deviations it names, ten of them as the new
  rows DEV-69 to DEV-78.
  DEV-30 no longer says that Pi's SDK restores a resumed session's tools
  (Pi's `createAgentSession` passes the initial tool names, as its CLI
  does). The missing `before_agent_start` result fields (`systemPrompt`,
  `message`) are an extension-API item in the [backlog](docs/backlog.md).
  Since R2 and R5 were merged, the plan records the error text of a raising
  `prepare_arguments` as the proposal DEV-79 (EXT-01 is closed with that
  limit), and
  DEV-10, DEV-18, DEV-26, DEV-45, DEV-48 and DEV-59 say what R2 and R5
  changed, including that a resolver a `session_start` handler registers
  is added again in each new session of the run.

- The MCP parity plan records the decision on the third goal check
  (section 7, Q12): the findings its triage neither fixes nor refutes are
  accepted as the deviations it names, six of them as the new rows DEV-80 to
  DEV-85 (the codemode output cap, an `mcp.json` with a number JSON cannot
  write back, no proxy support, stored API keys without Pi's `${VAR}`
  templates, extensions kept across a session replacement, no
  `constrained_sampling`). DEV-36, DEV-48, DEV-54 and DEV-67 say more
  precisely where pipy differs, Q12 corrects Q11's refutation of the stdio
  child leak on macOS before Python 3.13 (a fix slice of that triage closes
  the leak), and 173 rows are closed with a
  test and 119 with a limit. [MCP](docs/mcp.md) lists the missing proxy
  support, and the [backlog](docs/backlog.md) has proxy support, Pi's
  `auth.json` config values and `constrained_sampling` as follow-ons.

- The MCP parity plan, its acceptance note and the backlog hold the fix
  slices T3, T4 and T6 of the third goal check: DEV-27, DEV-31, DEV-32,
  DEV-45 and DEV-68 say what they changed, the rows they touch name their
  new tests, and the backlog's READ-IMG item is left with what `read` does
  without Pillow. No row changes its state: 173 rows are closed with a test
  and 119 with a limit.

- The MCP parity plan records the decision on the fourth goal check
  (section 7, Q13): the findings its triage neither fixes nor refutes are
  accepted as the deviations it names, eight of them as the new rows DEV-86
  to DEV-93 (the text-only render context, one-at-a-time tool calls of a
  model response, text-only partial results, the text-only `input` event,
  ignored `send_user_message` options, trailing newlines of a print or JSON
  prompt, object-only `details`, silent `input` handler errors). DEV-33 now
  says that `get_all_tools()` lists `codemode` only once something
  registers it, DEV-48 says that its callable snapshot is the plan's rule
  that the owner accepted (Q6), and 170 rows are closed with a test and 122
  with a limit. The [backlog](docs/backlog.md) has the extension-API items
  as follow-ons and points the parallel tools deferral at DEV-87.

- The MCP parity plan, its acceptance note and the backlog hold the fix
  slices V1 to V3 of the fourth goal check: DEV-32, DEV-33, DEV-44, DEV-45
  and DEV-55 say what they changed, DEV-79 (the error text of a raising
  `prepare_arguments`) is closed, and the rows they touch name their new
  tests. EXT-01 keeps its limit through DEV-85, so no row changes its state:
  170 rows are closed with a test and 122 with a limit.

- The MCP parity plan records the decision on the fifth goal check
  (section 7, Q14): the findings its triage neither fixes nor refutes are
  accepted as the deviations it names. `pipy mcp add --local` with a trust
  store that cannot be read writes nothing, where Pi writes the entry and
  then stops with an error (DEV-57, which now also names CMDL-06);
  `pipy mcp logout` waits for a running token refresh, at most 25 s, so that
  a refresh that ends in that time cannot store the tokens again (DEV-55); `ctx.get_all_tools()`
  has no `sourceInfo` (DEV-25). The [backlog](docs/backlog.md) has tool
  source metadata as an extension-API follow-on. When the fix slice X2 was
  merged, Q14 also accepted the new DEV-94: pipy orders the MCP tools of
  different servers by the configuration, where Pi's order follows the
  order in which the servers connected. With it 168 rows are closed with a
  test and 124 with a limit.

- The MCP parity plan records the decision on the sixth goal check
  (section 7, Q15): its eight findings are fixed by the slices Y1 to Y3 and
  none is accepted. DEV-31 and DEV-52 say what Y2 and Y1 changed, DEV-66
  says that the nested calls start codemode's result part, and the new
  DEV-95, a proposal for the final judgement, records that a wrapped `edit`
  row has no diff preview under other arguments and that its call part
  shows the diff of the row's own result. The rows the slices touch name
  their new tests in the acceptance note; no row changes its state: 168
  rows are closed with a test and 124 with a limit.

- The MCP parity plan records the decision on the seventh goal check
  (section 7, Q16): the two findings its triage does not fix are accepted
  as deviations. The live codemode row keeps the latest 256 nested calls of
  a script, where Pi's renderer keeps every call (the new DEV-96, which
  names RND-04 and CMD-26); the diff preview of a wrapped `edit` row comes
  from the row's own arguments and result (DEV-95, a proposal until now).
  The [backlog](docs/backlog.md) has both as follow-ons. CMD-26 is closed
  with a limit, so 167 rows are closed with a test and 125 with a limit.

- The MCP parity plan records the decision on the eighth goal check
  (section 7, Q17): seven of its findings are accepted as deviations, and
  the goal checks end with one final check after the fix slices of that
  triage. That check asks for each area whether the goal is reached, with
  no Critical gap and no gap a user would notice in normal use; edge cases
  it still finds go to the [backlog](docs/backlog.md). The new DEV-97 to
  DEV-101 record that an SSE `retry` field of more than 18 digits is
  ignored, that an exposure change taking an excluded tool out of the
  selection drops the pending tool restorations, that a tool result whose
  blocks are all text reaches the hooks as its joined text, that an empty
  `prepare_loadout` description is ignored, and that `api.on()` works only
  while an extension loads. DEV-36 (a further hash suffix for a name that
  belongs to another tool) and DEV-37 (an exposure change while a server
  is not connected) are accepted in those parts. The backlog has the
  follow-ons. HTP-07 and EXP-09 are closed with a limit, so 165 rows are
  closed with a test and 127 with a limit.

- Added a reproducible synthetic context-elision evaluation comparing unchanged
  automatic compaction with an evaluation-only stale read-output projection;
  includes all provider requests, fact retention, rereads and cache counters.

- Added user-facing codemode installation, scripting, module capabilities,
  limits and authority documentation, with linked developer reproduction and
  A–K acceptance evidence. Retained the isolation spike and deferred scope.

- Audited Pi 1.0 selected surfaces, reran the catalog/session comparison gates,
  and refreshed the pinned upstream system-prompt documentation topics.

- Recorded the upstream parity scope: retain the established Pi coding agent
  as the daily-use reference, queue a drift audit, and track MCP/codemode and
  the experimental durable runtime as separate scope decisions.

- Added a provider API capability and evidence matrix distinguishing incremental
  text/thinking, buffered completion, final tool calls, cancellation proofs,
  request-shape fixtures and dated live observations. Local transport tests
  verify Codex callbacks before terminal data and ordinary buffered fallback.

- Corrected stale architecture and harness status: the repository is public,
  native product sessions are separate from the metadata archive, SDK/JSON/RPC
  surfaces are shipped, and documentation is hosted. Historical bootstrap
  rationale retains its existing headings and links to current contracts.

## [0.3.0] - 2026-09-30

### Highlights

A curated summary of the largest changes in this release; the full entries
follow.

- GPT-6.1 Sol (`gpt-6.1-sol`) on `openai`, `openai-codex` and
  `github-copilot`, and the new default `openai-codex` model.
- Sign in with ChatGPT for the `openai` provider: `/login openai` and
  `/logout openai`.
- Sessions survive trouble: provider retries follow Pi's auto-retry and are
  shown with a countdown, an aborted or failed turn keeps its partial answer,
  a tool result that overflows the context no longer wedges the session, and a
  resumed session redraws its conversation and gets its model and thinking
  level back.
- Every assistant message stores its usage and cost, so totals survive resume
  and model switches; `/session` prints Pi's `Session Info` with a `Cost`
  section.
- The built-in tools behave like Pi's: `read`, `ls`, `grep`, `find`, `write`,
  `edit` and `@file` resolve paths like Pi with no deny list, `bash`, `grep`,
  `find` and `ls` cut long output with Pi's limits and notices, `edit` takes
  Pi's `edits[]`, and `bash` reports a non-zero exit as an error.
- Tool calls are drawn as Pi's tool boxes with Pi's rows and colours, and the
  default `pi` theme uses Pi's `dark` palette.
- The `/model`, `/thinking` and `/resume` selectors and the slash menu use Pi's
  fuzzy search.
- The system prompt is Pi's (`<tools>`, `<rules>`, `<docs>` sections) and is
  recorded in the transcript as system messages; models that accept
  mid-conversation system messages get prompt and tool changes in place, so
  the prompt cache prefix survives them, and Anthropic models that support it
  get the thinking effort mid-conversation.
- Reasoning is stored and replayed like Pi: the same model gets its thinking
  back with provider signatures and encrypted reasoning, other models get it
  as plain text.
- Skills run as Pi's `/skill:<name> [args]` commands.

### Breaking

- `--read-root`, `PIPY_READ_ROOTS` and the automatic reference roots are
  removed; the read tools open any path, including `.git`, ignored files and
  paths outside the workspace.
- `/skill <name>` and the bare `/skill` listing are removed; use
  `/skill:<name>`. `enableSkillCommands: false` only hides the commands. A
  skill without a frontmatter `name` is named after its directory.
- `edit` takes `edits[]` of `{oldText, newText}`; `old_string`, `new_string`
  and `replace_all` are gone.
- `write` overwrites an existing file and creates parent directories.
- `bash` reports a non-zero exit as an error ending in `Command exited with
  code N`; the `exit code: N` / `[output]` framing is gone.
- `grep`, `find` and `ls` take Pi's parameters and return Pi's output format.
- `/model <ref>` switches only on an exact reference and only for the current
  session; other text opens the model selector.

### Added

- The default system prompt is now Pi's (`system-prompt.ts`, with pipy's name
  and docs): a short preamble, then Pi's `<tools>` (one line per active tool),
  `<rules>` (the rules the active tools add, then Pi's two defaults) and
  `<docs>` (where pipy's README, docs and examples live) sections, before the
  appended prompt, context files, skills and working directory. The tool,
  rule and skill sections are rebuilt for each prompt from the active tools,
  so an extension that changes them sends only the changed sections. A
  replaced prompt drops the three new sections, as in Pi.
- Skills run as Pi's `/skill:<name> [args]` commands: the skill file is read
  again and sent as Pi's `<skill>` block, followed by the text after the name,
  and the TUI draws it as Pi's collapsible `[skill] <name> (ctrl+o to expand)`
  box, live and on resume. The slash menu lists the skills with their
  descriptions.
- Skill frontmatter `disable-model-invocation: true` keeps a skill out of the
  system prompt; it still runs through its command. Without `read`, skills are
  advertised for loading with `bash`, as in Pi.

- Reasoning is stored and replayed like Pi (DF1-F2b, DF1-F6b, SYS1c): an
  assistant message keeps Pi's ordered content -- thinking blocks with their
  provider signatures, text with its Responses message id and phase, tool
  calls with Gemini thought signatures -- and the adapter API that answered.
  The same model gets it back exactly (Anthropic signed and redacted
  thinking, OpenAI Responses/Azure/Codex reasoning items with
  `encrypted_content`, message ids and `fc_` item ids, Gemini
  `thoughtSignature`s); any other model gets the thinking as plain text, as
  Pi's `transformMessages` does. Azure now asks for the encrypted reasoning
  (`include`, `summary: "auto"`). Gemini thought parts are no longer part of
  the answer text. An aborted or failed turn keeps the thinking and tool
  calls streamed so far and Anthropic's `providerThinkingLevel`. The TUI
  draws thinking in block order for answers that were not streamed and on
  resume, and Ctrl+T (or a new hidden-thinking label) re-renders every
  thinking row, like Pi; the pipy-only deferred-reasoning buffer is gone.
  JSON/RPC messages carry the thinking blocks and `api`, and partials stream
  `thinking_delta` events.

- Sign in with ChatGPT for the `openai` provider, as in Pi (Pi `02eed88fd`):
  `/login openai` opens the OpenAI sign-in page, takes the browser callback
  when you press Enter (or a pasted redirect URL) and stores the subscription
  login in the auth store; `/logout openai` removes it. A new global
  `deviceId` setting names the installation. The access token is refreshed
  before a request and the rotated refresh token is written back under the
  auth-file lock. Requests with a ChatGPT token omit `prompt_cache_retention`
  and `prompt_cache_options`, the footer cost shows `(sub)`, the
  `subscription_sharing_usage_limit_exceeded` error links to ChatGPT usage and
  is not retried, and `subscription_sharing_usage_unavailable` /
  `subscription_sharing_user_unavailable` are retried.

- GPT-6.1 Sol (`gpt-6.1-sol`) on the `openai`, `openai-codex` and
  `github-copilot` providers, with Pi's rows (MC6, Pi `12c416e1a`): $2 input,
  $0.10 cached input, $2.50 cache writes, $10 output, 272K context (1.05M on
  Copilot) and 128K output. It rejects `reasoning.effort: "none"`, so thinking
  cannot be switched off: `off` is not offered and no off-state `reasoning`
  field is sent. A carried `off` clamps to the lowest offered level: `minimal`
  on Codex (sent as `low`), `low` on OpenAI and Copilot. Levels run up to
  `max`.
- Models that accept mid-conversation system messages now receive them in
  place, as in Pi (SYS1b, Pi `9e05370b2`). The leading prompt stays fixed
  and later prompt or tool changes arrive where they happened, so the prompt
  cache prefix survives them. The catalog carries Pi's compat flags:
  `supportsMidConvoSystemMessages` (OpenAI and Codex GPT-5.4 and later,
  Anthropic Opus 4.8/5/5.5, Sonnet 5.5, Fable 5/5.1, and the GitHub Copilot
  rows that already carried Pi's flag, including through its per-request
  OAuth token refresh),
  `supportsAdditionalTools`, `supportsMidConvoToolChanges` and
  `supportsDeveloperRole`; `supportsMidConvoToolAdditions` is honoured from
  `models.json`. Per API:
  - OpenAI Responses, Azure and Codex send a later update as a `developer`
    message (`system` when the model is not a reasoning model or has
    `supportsDeveloperRole: false`), and load tools added later in place as
    `additional_tools` or, without that flag, as a client `tool_search` pair;
  - Chat Completions sends updates in the instruction role, and with
    `supportsMidConvoToolAdditions` a `{role: "system", tools}` message;
    Mistral sends `system` messages;
  - Anthropic sends `system`-role messages before the next assistant turn,
    and on models with tool changes adds and removes tools with
    `tool_addition`/`tool_removal` blocks, a deferred placeholder tool and
    the `mid-conversation-tool-changes-2026-07-01` beta;
  - Google and Bedrock keep sending the replayed prompt, like Pi.

  A `before_agent_start` suffix or a `before_provider_request` prompt change
  forces the prompt for that request, which then collapses as before. The
  request budget counts the updates and every declaration kept on the wire.
- Anthropic mid-conversation effort, as in Pi (SYS1c, Pi `4e69b0c28`): on
  Claude Opus 5, Opus 5.5, Sonnet 5.5 and Fable 5.1 (`supportsMidConvoEffort`)
  requests think adaptively with `block_binding`, send the effort as
  `output_config` system messages (the current one last, and each earlier
  answer's own before it) and add the `mid-conversation-output-config` and
  `thinking-binding-controls` betas. Each answer records
  `providerThinkingLevel`, stored in the session and emitted in JSON/RPC
  messages.
- `/tree` navigation restores the active tools the target branch declares,
  as Pi's `navigateTree` does (SYS1c). Resume keeps the configured tools.

### Changed

- `/skill <name>` and the bare `/skill` listing are gone; use
  `/skill:<name>`. `enableSkillCommands: false` now only hides the skill
  commands from the menu, as in Pi: the skills stay in the system prompt and a
  typed `/skill:<name>` still runs.
- A skill without a frontmatter `name` is named after its directory, a plain
  `.md` file included (Pi): an unnamed `.pipy/skills/lint.md` is now `skills`.
- Skills and prompt templates are searched in Pi's order: installed packages
  first, then the project and global directories, then `--skill` /
  `--prompt-template` paths, so a default resource wins a name clash.
- Prompt-template and custom-command stores follow symlinks like Pi.
- The leading prompt has Pi's shape (SYS1c). OpenAI Responses and Azure send
  it as the first `input` item in the instruction role instead of
  `instructions`, and a request without messages sends a user item instead of
  a bare string; Chat Completions sends it in the instruction role
  (`developer` for reasoning models that accept it); an empty prompt sends no
  message; Codex sends `"You are a helpful assistant."` when the prompt is
  empty. A session made before SYS1a sends its prompt as a later system
  message to models that accept one, as in Pi.
- Auth store writes (`/login`, `/logout`) re-read `auth.json` under a file lock
  and change only their provider's entry, as Pi's `AuthStorage` does, so a
  credential another process or a token refresh wrote meanwhile is kept.
  `/logout openai` and `/logout github-copilot` keep the selected model when an
  environment key still covers its provider.
- The system prompt is recorded as Pi's tagged sections (SYS1b): the untagged
  `preamble` (the default or custom prompt), then
  `<addendum>` (appended prompts, now wrapped in their tag), `<project_context>`,
  `<skills>`, a new `<cwd>` section with the working directory, and pipy's
  `<resume>` block. A later run patches only the sections that changed. A
  `before_agent_start` suffix is no longer recorded in the transcript; it
  forces that run's prompt, as a forced prompt does in Pi.
- Tools loaded mid-run are declared by the next turn's system message instead
  of a marker on the loader's tool result, as in Pi (which removed
  `addedToolNames` and `supportsToolReferences`). Models without the new
  compat flags now receive such tools as ordinary definitions; Anthropic
  `tool_reference` result blocks are gone. Stored sessions no longer write
  `added_tool_names`.
- Selectors and slash completion follow Pi (DF1-F7b). `/model <ref>` switches
  only on an exact reference among the scoped or available models, for this
  session only (`Model: <id>`); other text opens the model selector with it
  as the search. The `/model` selector is Pi's: a search box with Pi's fuzzy
  ranking, only models with configured auth, the current model and the saved
  default marked, Tab between scoped and all models, Enter for the session
  and Ctrl+S (`app.models.save`, rebindable) to also save the default. The
  `/thinking` selector gains the same search box. The slash menu ranks
  commands with Pi's fuzzy filter, accepting a command inserts `/<name> `,
  and `/model` and `/thinking` complete their arguments. The `/resume`
  search takes Pi's fuzzy tokens, `"phrases"` and `re:` patterns. Slash
  commands are no longer drawn as user messages; a prompt template run draws
  its expanded text. `/model` and `/thinking` failures are red `Error: …`
  lines. The plain REPL keeps its `/model <ref>` resolver.
- Tool calls in the terminal UI are drawn as Pi draws them (TOOLS3): one
  padded box per call, grey while it runs, then green or red, with each
  tool's own rows. A collapsed `read` shows `read <path>:<range>` (or
  `[skill] <name>`, `read resource AGENTS.md`, `read docs …`); `grep` shows
  15 lines and `find`/`ls` 20, with `[Truncated: …]` warnings; `write`
  previews 10 lines of the content; `edit` shows its numbered diff in its box,
  computed before the edit runs, with the changed words of a one-line edit
  highlighted; `bash` shows `$ command`, the last 5 lines, a `[Full output: …]`
  warning and `Took Ns`. The `$ ` prompt on non-bash rows, the
  `[error] tool reported a failure` line and `Took` on non-bash rows are
  gone. Ctrl+O now re-renders every tool row, extension-rendered ones
  included, live and after a resume, and clears the scrollback like Pi.
  Rows use Pi's `toolPendingBg`/`toolSuccessBg`/`toolErrorBg`/`toolOutput`
  colours, which theme files can set (`tool_pending_bg_*`,
  `tool_success_bg_*`, `tool_error_bg_*`, `tool_output_*`). There is no
  syntax highlighting yet.
- Tool results carry Pi's `details` and the session file stores them
  (TOOLS3): truncation facts and limits for `read`/`grep`/`find`/`ls`/`bash`
  (with `fullOutputPath`), `edit`'s `diff` and `firstChangedLine`, and an
  extension tool's `ToolResult.details` (its JSON copy). They are never sent
  to a provider, and restored rows draw from them.
- The default `openai-codex` model is now `gpt-6.1-sol` (was `gpt-5.5`), as in
  Pi (MC6, Pi `12c416e1a`). `--native-provider openai-codex` without
  `--native-model` starts on it; the other defaults are unchanged.
- `read`, `ls`, `grep`, `find`, `@file` and `@image:` resolve paths the way
  Pi's tools do (READ2, Pi `path-utils.ts`): relative to the working
  directory or absolute, with `~` expanded, a leading `@` stripped and unicode
  spaces normalized, and without any deny list. Files under `.git`,
  `.gitignore` matches, generated directories (`node_modules`, `build`,
  `dist`, `.venv`, `.pipy`, …), suffixes such as `.lock`, `.map`, `.min.js`
  and `.d.ts`, `..` and paths outside the workspace all read now, including
  the `bash` full-output temp file. `read`, `@file` and `@image:` also try the
  names macOS gives screenshots (a narrow no-break space before `AM`/`PM`,
  NFD, a curly apostrophe). `ls` lists every entry. `grep` and `find` leave
  out only what `rg --hidden` and `fd --hidden` leave out: `.git` is searched,
  and `.gitignore` (inside a repository, and for `find` also outside one),
  `.ignore`, `.rgignore`/`.fdignore` and `.git/info/exclude` apply. `grep`'s
  Python fallback and `find` follow those rules, including rg's `glob`
  override. `find` accepts patterns that start with `/` or contain `..` or
  `\`.
- `write` and `edit` follow Pi's tools (READ2b, Pi `write.ts`, `edit.ts`,
  `edit-diff.ts`). Both resolve paths like the read tools, with no deny list
  and no size cap. `write` creates parent directories and overwrites an
  existing file. `edit` takes `edits[]` of `{oldText, newText}` (the
  `old_string`/`new_string`/`replace_all` arguments are gone; a JSON-string
  `edits`, a single edit object and top-level `oldText`/`newText` are still
  accepted, as in Pi). Each `oldText` must match once, exactly or after Pi's
  fuzzy normalization (trailing spaces, smart quotes, dashes, special
  spaces), and the edits must not overlap. A UTF-8 BOM and CRLF line endings
  survive the edit. Results and errors use Pi's texts (`Successfully wrote
  to …`, `Successfully replaced N block(s) in ….`, `Could not find the exact
  text in …`, Node's `EACCES: permission denied, open '…'`), and the diff row
  shows Pi's numbered `+NN`/`-NN` lines. Mutations of one file are
  serialized, as in Pi.
- `bash` reports results like Pi (TOOLS2): the output alone on success; a
  non-zero exit is an error ending in `Command exited with code N` (a
  signal-killed shell reports `128 + n`), and a timeout or abort ends in
  `Command timed out after N seconds` or `Command aborted`. The `exit code:
  N` / `[output]` framing is gone.
- The `!`/`!!` shortcut keeps its output like Pi's `bash-executor.ts`:
  ANSI escapes and control characters are removed, the last 2000 lines or
  50 KB are kept (was 16 KB) and the full output goes to a temp file. The
  model sees Pi's `bash` message text (``Ran `cmd` `` with the output in a
  fenced block, `Command exited with code N`, `(command cancelled)`, `[Output
  truncated. Full output: …]`), and the rows show the last 20 lines with
  `(exit N)`, `(cancelled)` and the full-output path, following Ctrl+O. In
  the terminal UI a `!` command no longer stops after 600 seconds; Escape
  cancels it, as in Pi.
- Tool rows show Pi's headers: `grep /pattern/ in path (glob) limit N`,
  `find pattern in path (limit N)`, `ls path (limit N)`, and `write`/`edit`
  paths with the home directory shortened to `~`.
- `ls` sorts like Pi's `localeCompare` (ICU root collation): punctuation,
  then digits (`10` before `9`), then letters with accents and case as minor
  differences, other scripts after Latin. pipy uses a collation table
  measured on Node, so characters outside it can differ from Pi.
- `find` and `grep`'s Python fallback apply the global git excludes file
  (`core.excludesFile`, else `~/.config/git/ignore`) where rg and fd do.

- The terminal UI follows Pi's look more closely (DF1-F7, Pi `1b347794e`):
  - The default `pi` theme uses Pi's `dark` theme colours: accent, dim and
    muted text, `[Context]` headings, errors, warnings, the blue user message
    background, reasoning text and the tool boxes' 256-colour fallbacks. The
    editor border takes the thinking level's colour and turns green while the
    input starts with `!`; the ` ! bash ` label on the border is gone.
  - `/compact` and automatic compaction redraw the chat as Pi does: the kept
    messages, then the `[compaction]` row at once (a padded box in Pi's
    summary colours, also for `[branch]` rows), instead of a
    `compacted conversation context` notice.
  - A running `bash` row shows `Elapsed Ns`, updated every second, until
    `Took Ns` replaces it.
  - Status lines lose the `pipy  pipy:` prefix and are dim, like Pi's; the
    Ctrl+O, Ctrl+T, Shift+Tab and `/thinking` statuses use Pi's texts
    (`Tool output: expanded`, `Thinking level: high`, …).
  - Startup no longer leaves a stale editor frame above the header, and
    `quietStartup` hides the header and resource listing in the terminal UI
    too. The untrusted-project warning follows the restored session.
  - `--print`, `--mode json` and `--mode rpc` no longer write the startup
    chrome, prompt echo or footer to stderr; a successful run leaves stderr
    empty.

- The `bash`, `grep`, `find` and `ls` tools handle long output the way Pi's
  do (TOOLS1, Pi `4df157433`), and take Pi's parameters and descriptions:
  - `bash` keeps the last 2000 lines or 50 KB (was 16 KB), saves the full
    output to a temp file (`pipy-bash-<id>.log` in the system temp directory)
    and ends with `[Showing lines X-Y of N. Full output: <path>]`, which
    `read` can open (READ2).
  - `grep` takes a regex (or `literal`), `glob`, `ignoreCase`, `context` and
    `limit` (default 100). Rows are `path:N: text` relative to the search
    path, with `path-N- text` context lines; long lines are cut to 500
    characters. It uses `rg` when installed, else a Python search with the
    same rules. It no longer skips control-character or secret-shaped files.
  - `find` matches like `fd --glob`: a pattern without `/` matches names at
    any depth, smart case, directories end in `/`; `limit` defaults to 1000.
  - `ls` takes an optional `path` and `limit` (default 500) and lists names
    sorted case-insensitively, with `/` after directories.
  - Every cut ends with Pi's notice, such as `[100 matches limit reached. Use
    limit=200 for more, or refine pattern]` or `[50.0KB limit reached]`,
    instead of `... (truncated)`. Empty results read `No matches found`,
    `No files found matching pattern` or `(empty directory)`.

- The system prompt and tool declarations are now part of the transcript, as
  in Pi (`9e05370b2`, SYS1a). The first run of a session records a
  `role: "system"` message:
  - its only section, `preamble`, holds pipy's prompt;
  - `toolsAdded` lists every tool the model can call.
  Later runs record one only when the prompt or the tools change (section
  patches, `toolsAdded`/`toolsRemoved`), and so does a tool change inside a
  run. `--mode json` and `--mode rpc` emit it as
  `message_start`/`message_end` after `turn_start` and before the user
  message, and `agent_end.messages` starts with it. RPC `get_messages`
  returns it. The session file stores it as a `message` entry. A compaction
  entry stores the replayed state as `systemMessage` and replaces earlier
  system messages with it. The TUI draws nothing for it, and `/tree` shows
  `[system]`. Provider requests are unchanged: pipy sends the prompt out of
  band and never sends later system messages, which is what Pi does for
  models without mid-conversation system messages. `automation_pi_comparison.py`
  passes against Pi `4df157433` again. Per-model mid-conversation
  serialization and Anthropic mid-conversation effort are backlog SYS1b.

- Ctrl+O now expands and collapses tool results already on screen, not only
  the ones rendered afterwards.

### Removed

- `--read-root`, the `PIPY_READ_ROOTS` environment variable, the automatic
  reference roots found in `AGENTS.md` and docs, and the `Reference roots`
  block in the system prompt (READ2). They only widened what the read tools
  could open; those tools now open any path, as in Pi.

### Fixed

- Session cost and token totals are kept (USAGE1, Pi `1b347794e`). Every
  assistant message now stores its usage (uncached input, output, cache reads
  and writes, total tokens and the cost per part, priced from the model's
  catalog row) and the provider and model that answered. The footer, `/session`
  and `--mode rpc` `get_session_stats` sum the stored messages of the whole
  session, every branch included, so the totals no longer reset on `pipy -r` or
  a `/model` switch. The footer shows Pi's parts: `↑` is uncached input, each
  count appears only when non-zero, `CH` is the latest response's cache hit
  rate, and counts use Pi's format (`12k`). `/session` prints Pi's
  `Session Info` block with message counts, tokens (cached and uncached input)
  and a `Cost` section with a per-model breakdown and re-billed cache.
  `--mode json`/`--mode rpc` assistant messages carry Pi's `usage` object and
  `provider`/`model`. Sessions stored before this change load unchanged and
  count as zero.
- An aborted or failed turn is no longer lost (DF1-F6, Pi `4df157433`). The
  assistant message is kept with the text streamed so far and a stop reason
  (`aborted`, or `error` with its message), stored in the session and shown
  again on resume as the partial text followed by `Operation aborted` or
  `Error: <message>`. As in Pi, it is never sent to a provider again: every
  request (and the compaction summary request) skips it, so the next prompt
  continues from the last complete turn. `--mode json`/`--mode rpc` assistant
  messages now carry `stopReason` (`stop`, `toolUse`, `aborted`, `error`) and
  `errorMessage`; `/tree` shows a stopped turn without text as
  `assistant: (aborted)`. The fake `fake-tools` model streams a partial
  answer before waiting when a prompt starts with `STREAMBLOCK`.

- Provider retries are visible and follow Pi's agent-level auto-retry
  (DF1-F4, Pi `4df157433`):
  - The TUI shows the failed attempt as `Error: <message>` and replaces
    `Working...` with `Retrying (1/3) in 2s... (escape to cancel)`, counting
    down. Escape cancels the retry. Exhausted retries end with `Retry failed
    after 3 attempts: <error>`.
  - Every provider is retried, not only OpenAI-Codex. Pi's classifier decides
    (overloaded such as a 529 `overloaded_error`, rate limits, 5xx, network,
    timeouts, early stream ends, "you can retry your request"). Quota, billing
    and context-overflow errors are never retried.
  - A failure after partial output is retried too, and the new answer replaces
    the partial one. Backoff is exactly `retry.baseDelayMs * 2^(n-1)`, with no
    jitter.
  - A Codex stream `error` event now reads `Codex error: <message or code>`,
    and `response.failed` reads the server's message, so the classifier sees
    their text. A mid-stream `server_is_overloaded` is retried.
  - JSON and RPC emit `auto_retry_start` for each retry and one
    `auto_retry_end` per sequence (it was one per attempt). A cancelled retry
    reads `Retry cancelled`. The retried attempt's `message_update` text starts
    over.
  - After a failed turn the footer context no longer jumps (e.g. 0.6% to
    7.2%). It keeps the last successful response's usage, as in Pi.
- A turn whose tool result alone overflows the context window no longer wedges
  the session (DF1-F5). That turn is still refused, as in Pi, but the next
  prompt now compacts it away. Two changes follow Pi (`4df157433`):
  - Compaction and branch-summary requests cut each tool result to its first
    2000 characters plus `[... N more characters truncated]` (Pi
    `serializeConversation`), so the summary request no longer fails its own
    size check.
  - In a persistent session, an automatic cut that keeps only the new prompt
    writes a compaction entry whose `firstKeptEntryId` is its own id (Pi
    `appendCompaction(summary, null)`) instead of refusing with `retained
    history has no durable origin`. Reopen, fork and clone honor it.
  A removed range that is still too large after truncation (for example a huge
  paste) stays refused until `/new`, as in Pi.
- `--mode rpc` no longer stops running turns after a `follow_up` arrives
  before an idle `steer` has started. The session worker could exit, so later
  prompts were accepted but never ran, `compact` never answered, `get_state`
  kept reporting `isStreaming: true` and `new_session` or `cycle_model`
  answered `session is not idle`. It depended on timing and also affected
  0.2.0.

- A resumed conversation is shown again. Startup with `-r`, `--continue` or
  `--session`, `/resume`, `/tree` navigation, `/fork`, `/clone`, `/new` and
  `/import` redraw the transcript from the active branch, as Pi does: user and
  assistant messages, tool calls with their results, `!` shell rows,
  `[compaction]` and `[branch]` summaries (Ctrl+O expands them) and extension
  entries. Before, the screen stayed empty although the model had the context.
- A resumed session gets its model and thinking level back. pipy now records a
  `model_change` with a new session's first message and on every model switch
  (plus a `thinking_level_change` when the switch clamps the level), and
  opening a session restores its last model (unless `--native-provider` or
  `--native-model` pins one) and thinking level (unless `--thinking` is
  given), at startup and after `/resume`, `/fork` and `/clone`. A model that
  cannot be used prints `pipy: Could not restore model …` at startup and keeps
  the default. Before, a resumed session started at the default thinking
  level and model.

## [0.2.0] - 2026-09-29

### Highlights

A curated summary of the largest changes in this release; the full entries
follow.

- Current model rows from Pi's generator (`4df157433`): Claude Opus/Sonnet 5.5
  and 5, Fable 5/5.1, Opus 4.8, GPT-6 Sol/Luna/Astra, GPT-5.6 and Gemini 3.5
  Flash, with Pi's provider defaults and thinking maps.
- Context files and skills load the way Pi loads them: `AGENTS.md` or
  `CLAUDE.md` per directory, `.agents/skills/` roots, and symlinks followed.
- Prompt caching for OpenAI, OpenAI-Codex, Azure, Anthropic and Bedrock, with
  `PIPY_CACHE_RETENTION=long`.
- `/thinking` sets the session's thinking level, and the footer shows the live
  level.
- Session cost comes from each model's catalog row, priced like Pi's
  `calculateCost`.
- New `xai` and `github-copilot` providers, with `/login github-copilot`.
- `read` pages like Pi's `read`: `offset`/`limit`, 2000 lines or 50 KB per call,
  and a notice that says where to continue.
- `just catalog-drift` reports where the built-in catalog differs from Pi's.
- Fixes from live dogfooding on OpenAI-Codex: a model switch keeps the
  conversation, `edit`/`write` diffs no longer corrupt the TUI, Escape no longer
  freezes the frame on a WebSocket stream, and tool rows no longer show argument
  dumps.

### Added

- New `xai` and `github-copilot` providers, following Pi (`4df157433`).
  `xai` serves Pi's Grok 4.3 to 4.7 rows over the OpenAI Responses API with
  `XAI_API_KEY` (default `grok-4.7`). `github-copilot` serves Pi's 33 Copilot
  rows (Claude, GPT, Grok, Gemini, Kimi, MAI), each on the API family Copilot
  uses for it (default `gpt-5.4`). See `docs/providers.md` (GitHub Copilot).
  - `/login github-copilot` runs GitHub's device-code login, including GitHub
    Enterprise domains. It lists the account's models and enables the ones
    whose policy is unconfigured. `/logout github-copilot` removes the
    credential. `COPILOT_GITHUB_TOKEN` also works.
  - Requests go to the endpoint named in the Copilot token and refresh the
    token when it has less than five minutes left. They carry Copilot's editor
    headers plus `X-Initiator`, `Openai-Intent` and, when an image is sent,
    `Copilot-Vision-Request`. Claude models use Bearer auth. After a login,
    model lists show only the account's models.
  - Not ported: Pi's xAI OAuth login, and cost tiers. A refreshed Copilot
    token is kept in memory rather than written back to the auth store.
- `/thinking` sets the thinking level for the current session, as in Pi
  (`4df157433`). `/thinking <level>` takes any level the model offers, in any
  case. A bare `/thinking` opens a selector of the model's levels with Pi's
  descriptions, the current level marked `✓` and the default marked
  `· default`. Enter applies the level for this session. The new
  `app.thinking.save` binding (Ctrl+S, rebindable) also saves it as
  `defaultThinkingLevel`.
- `just catalog-drift` compares the built-in model catalog with Pi's
  generated catalog and reports rows or values that differ. This covers
  context window, max tokens, cost, thinking maps, API family, base URL and the
  compat flags pipy reads. Intentional differences are listed in
  `scripts/catalog_drift_allowlist.json`. It is a manual check, not part of
  `just check`. See `docs/provider-catalog.md` (Catalog drift check).
- Context files now load the way Pi loads them (Pi `4df157433`). In each
  directory pipy takes the first file that exists from `AGENTS.override.md`,
  `AGENTS.md`, `AGENTS.MD`, `CLAUDE.md`, then `CLAUDE.MD`. It stops ignoring
  `CLAUDE.md`, so projects whose instructions live only in `CLAUDE.md` now get
  them.
  - Inside a linked git worktree nested in its main checkout, the main
    checkout's same-named file is skipped, as in Pi.
  - The files reach the model as Pi's `<project_context>` section, with one
    `<project_instructions path="...">` block per file.
  - The startup `[Context]` list comes from the same loader.
- Skills now come from Pi's roots and in Pi's layout:
  - project `.agents/skills/` directories from the cwd up to the git root
    (trusted projects only), and `~/.agents/skills/`;
  - a `<name>/SKILL.md` directory is one skill, named after its directory;
  - `.gitignore`, `.ignore` and `.fdignore` files inside a skills directory
    apply.

  A `.agents/skills/` directory in the project or any parent directory now makes
  the project need trust. The skills advertisement is wrapped in Pi's `<skills>`
  section.

- The built-in catalog now carries Pi's current frontier rows. Costs, context
  windows, max tokens and thinking maps come from Pi's generator at
  `4df157433`. The new rows are:
  - Anthropic: Claude Opus/Sonnet 5.5, Opus/Sonnet 5, Fable 5/5.1, Opus 4.8 and
    Haiku 4.5.
  - OpenAI and Codex: GPT-6 Sol/Luna/Astra and GPT-5.6 Terra/Luna, plus
    GPT-5.6 Sol on OpenAI.
  - Google and Vertex: Gemini 3.5 Flash and 3.1 Flash Lite.
  - Bedrock: `us.` mirrors of Claude 5.x, Fable 5, Opus 4.8 and Haiku 4.5.

  Claude 5.x and Fable use adaptive thinking, and `max` reaches
  `output_config.effort`. OpenRouter Claude rows are not mirrored yet, because
  Pi routes them through an Anthropic-Messages transport that pipy lacks.

- OpenAI prompt caching now follows Pi (`4df157433`), so consecutive turns in
  one session can reuse the provider's prompt cache:
  - OpenAI-Codex sends the session id (cut to 64 characters) as the body
    `prompt_cache_key` and as the `session-id` and `x-client-request-id`
    headers, on SSE and WebSocket. Before, the WebSocket used a fresh id per
    attempt and SSE sent none.
  - OpenAI Responses sends the key plus Pi's affinity headers (`session_id` and
    `x-client-request-id`, or `x-session-id` for OpenRouter).
    `PIPY_CACHE_RETENTION=long` (Pi's `PI_CACHE_RETENTION`) asks for 24-hour
    retention, or a 30-minute `prompt_cache_options` TTL on GPT-5.6 and later.
  - Azure OpenAI sends the key.
  - Compaction and branch summaries send no cache key and use a fresh routing
    id, as in Pi. Azure is the exception: Pi sends it that routing id as the
    key.

- Anthropic prompt caching now follows Pi (`4df157433`). Before, pipy sent no
  `cache_control`, so Claude never reused a cached prefix.
  - Anthropic Messages marks the system prompt, the last tool, and the last
    block of a trailing user message with `cache_control: {type: "ephemeral"}`.
    The system prompt is now sent as a text block, and omitted when empty.
  - Bedrock Claude marks the system prompt and the last user block, but not
    tools. Only Pi's cache-capable Claude families get the markers:
    3.5 Haiku, 3.7 Sonnet, 4.x and 5.x. `AWS_BEDROCK_FORCE_CACHE=1` turns them
    on for ids that do not name Claude, such as application inference
    profiles.
  - `PIPY_CACHE_RETENTION=long` asks for the 1-hour TTL (`ttl: "1h"`).
    Compaction and branch summaries send no markers.
  - The 1-hour part of a cache write is read from the usage
    (`cache_creation.ephemeral_1h_input_tokens`) and priced at twice the input
    rate, as in Pi.
  - models.json `compat.supportsLongCacheRetention`,
    `compat.supportsCacheControlOnTools`, `compat.sendSessionAffinityHeaders`
    and `compat.sessionAffinityFormat` work as in Pi. An OpenRouter Anthropic
    endpoint gets the `x-session-id` header.

- Terminal `/import` now stages its permissive copy through the existing
  presentation path, then adopts that durable copy through the native transition
  owner. The owner validates the current terminal lease before the switch hook,
  claims the imported file before guarded state-first publication, retires the
  old claim before rebuilding history, and releases the adopted claim on normal
  or fatal teardown. Confirmations, recovery for missing recorded workspaces,
  controlled diagnostics, and partial-copy behavior remain unchanged.

- Terminal `/fork` and `/clone` now use the native transition owner. They
  snapshot the guarded active tree, claim and publish the child before releasing
  the source lease, and preserve terminal diagnostics, footers, and the detailed
  fork extension gate. Empty terminal sessions now refuse either command rather
  than creating an empty child; import and Python/RPC transition behavior are
  unchanged.

- Terminal `/new` now uses the native transition owner. Persistent terminal
  sessions create and claim a sibling before state-first replacement and release
  the adopted claim on teardown; in-memory terminal sessions remain file-free.
  Existing terminal diagnostics, footers, and extension-switch gating are
  preserved, while Python and RPC `new_session` semantics remain unchanged.

- Terminal `/resume` now adopts resolved native session targets through the
  canonical transition owner. Each stream lifetime claims its initial durable
  tree, strict-loads and workspace-validates a candidate before state-first
  replacement, and releases the current claim on normal or fatal teardown.
  Same-file aliases are no-ops; picker, listing and session-management
  presentation remain unchanged.

- Persistent Python product sessions can now fork or clone, create an empty
  sibling session, and strictly switch to one exact durable session in place.
  The native transition owner preserves the facade lifetime, canonical path
  claims, extension gates, and state-first history rebuild. RPC now adopts the
  same native owner for `new_session`, strict `switch_session`, `fork`, and
  `clone`, preserving correlated outcomes and the native idle-only control
  boundary.

- Direct RPC bash now emits bounded, line-gated and secret-redacted
  `bash_execution_update` records before its correlated terminal response.
  Per-operation relays isolate update correlation and let direct process cleanup
  proceed while a stdout consumer is blocked; terminal bash output remains the
  authoritative independently redacted result.

- Direct RPC bash operations can now be cancelled as an abort-all snapshot of
  their current exact operation identities. The restricted command sandbox
  starts each child in a separate process group, terminates and reaps that
  group on explicit abort or timeout, preserves bounded redacted output, and
  distinguishes explicit cancellation from timeout in the correlated result.

- Python embeddings can now reopen one exact durable native product-session
  JSONL file with `open_product_session(...)`. Reopen validates the workspace
  header, strictly rejects malformed or structurally invalid durable records,
  reconstructs the active native context with the explicitly supplied provider,
  and prevents simultaneous same-process public facades for canonical-path and
  symlink aliases. CLI recovery behavior and cross-process coordination are
  unchanged.

- RPC `compact` now runs the native semantic-compaction owner as one idle-only,
  cancellable worker operation, with correlated compaction lifecycle records and
  truthful state/result projection. `set_auto_compaction` now persists the real
  effective policy rather than an RPC-local flag; automatic preflight cuts emit
  threshold or overflow lifecycle reasons. Summary provider output, retry phases
  and usage remain private.

- RPC model and thinking controls now use the native provider-mutation owner.
  Catalog-backed sessions expose available tool-capable selections, switch the
  actual next provider request while idle, and refresh supported thinking levels
  with durable state-first entries. Model switches reset coding history and
  usage; thinking-only refreshes retain them. Static injected providers remain
  truthful singleton fallbacks. Live credentials and provider acceptance remain
  unverified dogfood work.

- RPC now adopts the native coding-session control atomically. Native queue
  state owns prompt/steer/follow-up admission, abort, exact claims and
  settlement; RPC retains LF JSONL framing, correlation, output projection and
  direct bash. The wake channel carries wake/EOF only, literal product content
  remains intact, and promoted runs publish `agent_end`, `queue_update`, then
  the next `agent_start`; protocol idle follows the later true-idle re-poll.

- Ordinary persistent Python product-session submits now use the native coding
  queue's atomic managed-operation claim for the complete submit-to-idle drive,
  including extension settled-hook continuations. The native lifetime settles
  the exact token on every exit, and a once-bound queue signal view replaces the
  facade-owned cancellation slot. Public submit, cancellation, result and close
  semantics are unchanged; no concurrent SDK controls or RPC serialization
  changes are introduced.

- The coding input owner now contains an internal, guarded external-admission
  mechanism. It reserves and claims one exact operation, queues steering before
  follow-ups, atomically promotes settlement, and signals a fresh accepted-abort
  latch outside the queue guard. Ordinary product-session submits now adopt its
  idle-only operation entry; RPC, selectors, extensions, and agent-loop delivery
  remain unchanged.

- Branch-summary tree selection now runs through canonical private provider
  execution with one frozen request and captured bounded retry policy. Retry
  events, deltas, and summary usage stay outside ordinary product projections;
  provider and backoff cancellation settle manual pending input. Selection
  rejects generated text when its original
  tree, leaf, coding history, provider binding, extension generation, or
  publication window changed. Successful selection publishes the tree and coding
  projection coherently, clears branch-bound extension inputs, and durably appends
  the exact accepted entry in order. Append failure preserves accepted live state;
  retained controls invoked by a provider worker do not require a new effect lease.

- Manual and automatic semantic compaction now use the canonical bounded retry
  mechanism for prepared providers. One captured policy and frozen private
  summary request span all logical attempts; retry admission and final acceptance
  validate the original compaction witness, and cancellation or exhaustion
  publishes no summary. Branch summaries keep their existing provider-owned
  behavior.

- Ordinary native product requests now capture retry settings once per request
  and use bounded caller-managed retries for the prepared OpenAI Codex
  capability. Retries reuse the prepared body and headers, preserve prior tool
  effects, stop on provider progress or reported usage, and revalidate the
  original coding context before reissue. Cancellation covers both backoff and
  provider phases; exhausted failures still leave the next prompt usable.
  Other providers, branch summaries, and the compatibility SDK runtime retain
  their existing behavior. RPC now persists exact-boolean `set_auto_retry`
  through the precedence-aware settings owner and can cancel only the exact
  active ordinary retry phase with `abort_retry`; it neither owns a retry latch
  nor exposes retry activity in state.

- Native compaction entries can now durably retain one exact user message plus a
  later tool-cycle suffix. Reopen and fork apply anchored and subsequent cuts in
  effective chronological order, reject invalid or synthetic anchors, strictly
  remap both references, and restore model/thinking settings from full ancestry.
  Known-limit automatic pressure now uses this form when the newest user group
  still does not fit after older whole groups are removed.

- Canonical history compaction now records exact retained and removed message
  objects and can purely select older settled tool cycles after the latest exact
  user while preserving the newest cycle. Guarded acceptance verifies a real,
  identity-preserving removal and permits a truthful zero whole-group count.
  Live known-limit automatic compaction can now activate the cycle selector;
  manual and unknown-limit compaction keep their existing whole-group behavior.

- Terminal native agent results now enumerate the canonical messages appended
  during the accepted run independently of retained provider context. This
  preserves earlier tool cycles for automation and completion consumers when
  within-run context cuts remove them from retained provider context.

- Native requests now use estimated declared/explicit context budgets, including
  system/messages/tools/images, safety and an output reserve. Optional pipy-only
  `compaction.contextWindow` limits the selected model. Known pressure permits one
  safe summary attempt, including older complete tool cycles when needed;
  ordinary hooks run once before final admission.
  Manual and automatic summaries preflight their own input. Invalid budgets and
  final overflow refuse recoverably; `keepRecentTokens` remains inactive and
  estimates do not guarantee provider fit. A persistent first-iteration cut to the
  new user can refuse its not-yet-durable origin; normal settlement then records
  that user once for subsequent operations. Manual `/compact` remains available.

- Native request preparation can now settle a typed recoverable refusal without
  calling the provider or creating an empty assistant message. Product snapshots
  retain the separate failure, earlier tools and usage survive, and the next
  prompt can continue. Bounded archive results expose only a safe classification;
  print mode suppresses stale earlier answers. Model-budget admission now uses this
  same refusal path.
- Python embeddings can now use `create_product_session` with an explicit
  tool-capable provider for persistent native coding: repeated literal prompts,
  real tools, fixed full-content events, immutable idle snapshots, cross-thread
  cancellation and once-only disposal. Workspace preparation retains existing
  instruction loading and fail-closed project trust. Sessions are ephemeral by
  default and create no workflow archive; the one-shot CLI runtime keeps its
  compatibility semantics. Optional diagnostic callbacks receive write fragments.
- RPC active-run `abort` now interrupts model-driven tools through the canonical
  cancellation worker, as well as provider and semantic-summary execution.
  Completed tool effects remain recorded and uncooperative tools retain bounded
  cleanup. The separate direct RPC bash cancellation boundary is unchanged.

- Native coding composition now has an internal persistent lifetime that yields
  at idle and continues with the same conversation and resources. The stream
  entrypoint shares its loop and once-only cleanup.

- Python extension tools can now activate additional registered tools during
  execution with `ctx.set_active_tools(...)`. Purely additive changes persist a
  provider-agnostic load-point marker on that tool result; supported first-party
  Anthropic Claude 4.5+ requests keep the new definitions out of the immediate
  cache prefix with `defer_loading: true` and load them at the result with
  `tool_reference`, while supported OpenAI Responses and OpenAI Codex Responses
  models now load them at the same durable result with completed client
  `tool_search_call`/`tool_search_output` items. Older/custom-disabled models
  and removals safely send the complete current tool list. Kimi Chat
  Completions deferred tools remain a separate follow-on.
- Python extensions can now register Pi-shaped durable entry renderers with
  `api.register_entry_renderer(...)`. `ctx.append_entry(...)` records receive a
  live product-TUI component with full stored-entry metadata plus current
  expanded/width/theme context; startup replay, `/resume`, expansion changes,
  and `/reload` use the same independent registry. Entry renderers stay inert
  in print/JSON/RPC modes, and their output never enters session JSONL,
  provider context, protocol stdout, or the summary-safe archive.
- Python extensions can now observe Pi's payload-free `agent_settled`
  lifecycle hook once a provider/tool run is truly idle. Automatic retry,
  compaction work, and queued steering/follow-up/extension prompts finish
  first; unexpected mid-run failures still settle, and a settled handler may
  schedule a new run without blocking on stdin. JSON/RPC protocol events remain
  mode-owned, so their streams still emit exactly one `agent_settled`.
- Python extensions can now register Pi-shaped `before_provider_headers`
  handlers. Each real HTTP provider request exposes a mutable header map after
  request-scoped assembly; handlers run serially, may add/override values or set
  one to `None` to delete it, and fail soft. Bedrock mutations occur before
  SigV4 signing, while OpenAI Codex retries and WebSocket-to-SSE fallback reuse
  one transformed snapshot without re-firing the hook. Header data remains
  live-only and never enters session archives or JSON/RPC protocol output.
- Project-trust extensions now ship end to end. Before an unresolved decision,
  pipy activates only global and explicit CLI extensions and runs their
  `project_trust` handlers serially; `undecided` continues, the first yes/no
  wins, failures warn and continue, and only exact `remember=True` persists the
  exact cwd. Headless UI choices are inert and notifications remain stderr-only.
  The same activation instances feed provider-catalog construction and the
  initial live session, so module top-level code runs once while project and
  project-package extensions remain gated. Normal extension contexts expose
  zero-argument `is_project_trusted()` and `isProjectTrusted()` run-local reads.
- RPC mode now implements Pi's read-only `get_entries` (including optional
  `since` slicing) and `get_tree` session-inspection commands, bringing pipy's
  green RPC baseline to all 31 Pi command types. Both return a coherent session
  entries/tree and leaf snapshot; deep linear trees use depth-safe iterative
  serialization.
- RPC mode now emits Pi's payload-free `agent_settled` event after the final
  `agent_end` when the session reaches true idle. Queued steer/follow-up runs do
  not emit a premature settled event between runs.
- `--mode json` now also emits Pi's payload-free `agent_settled` as the final
  event after the run's `agent_end`. The one-shot json driver settles into idle
  when the run returns, matching Pi's `_runAgentPrompt` `finally` that `--mode
  json` forwards. The extension-surface hook now ships independently without
  duplicating this protocol event.
- `openai-codex/gpt-5.6-sol` is now a built-in Codex model (372K context, image
  input) with a seventh thinking level, `max`. The thinking vocabulary is now
  `off|minimal|low|medium|high|xhigh|max` across the CLI `--thinking`/`:level`
  suffix, settings, extension controls, RPC, and `models.json`. Shift+Tab
  cycling is model-aware: every reasoning model cycles the ordinary tier and
  appends `xhigh`/`max` only when the active model maps them, so Sol cycles all
  seven levels. The Codex request now clamps an unsupported stored level to the
  nearest supported one and emits it as `reasoning.effort` (matching Pi's
  per-request `clampThinkingLevel`); e.g. a stored `max` sends `effort: "max"`
  on Sol and clamps to `xhigh` on GPT-5.5. Sol renders a `372k` status budget.
  GPT-5.5 remains the Codex default; no bare `gpt-5.6` alias is added.
- Extension UI editor text helpers now expose Pi-canonical camelCase aliases:
  `ctx.ui.getEditorText()`, `ctx.ui.setEditorText(text)`, and
  `ctx.ui.pasteToEditor(text)`. The existing snake_case helpers remain
  available as Python convenience aliases.
- Rich extension custom-message renderers now refresh their existing TUI block when the live tool-output expanded flag changes, matching Pi's `MessageRenderer(..., { expanded })` behavior without persisting rendered rows.
- Live custom editor components now receive Pi-shaped app-action delegation:
  keybinding specs, model/thinking/tool/follow-up handlers, external-editor
  (`app.editor.external`) handoff, Escape/Ctrl-D and paste-image callbacks,
  draft preservation, and Ctrl-C remains on the terminal interrupt path. The
  built-in editor now also opens `$VISUAL`/`$EDITOR` from the resolved
  `app.editor.external` binding, default Ctrl-G, as an undoable edit. The
  default Ctrl-G editor binding is reserved from extension shortcuts; extensions
  that still register Ctrl-G now fail activation as a reserved shortcut.
- Project-trust core now gates project `.pipy` settings and resources before
  startup loads them. Decisions live in owner-private `<config>/trust.json`
  with closest-ancestor lookup; global-only `defaultProjectTrust` accepts
  `ask|always|never`; and `--approve`/`-a` plus `--no-approve`/`-na` override
  one run without persistence (the last flag wins). Untrusted runs retain
  global resources/packages and explicit CLI sources, keep `AGENTS.md`/`pipy.md`
  context behavior, and exclude project settings, extensions, skills,
  templates, commands, system-prompt files, and project package declarations.
  Print/JSON/RPC/help/list-model paths fail closed without trust prompts or
  protocol output.
- Interactive project trust now ships end to end. An unresolved interactive TTY
  opens Pi's five-choice startup selector (current folder, parent, session-only,
  decline, or session-only decline); `/trust` shows saved/inherited and current
  state and persists a next-restart decision without hot-loading resources; and
  `/reload` narrowly saves trust when a previously resource-free trusted run
  explicitly loads a newly created protected input. `/settings` now controls the
  global `defaultProjectTrust` enum. `install`, `remove`/`uninstall`, `list`, and
  `config` accept command-local `--approve`/`--no-approve`; untrusted listings
  omit project entries, global operations remain usable, and local writes fail
  before mutation. Package `update` realignment remains separate.


### Removed

- `pipy.md` and `PIPY.md` are no longer context files. Pi has no equivalent;
  rename them to `AGENTS.md`. Skills without a frontmatter `description` no
  longer load, matching Pi's `loadSkillFromFile`.
- The pipy-only one-shot Python SDK facade has been removed outright. Python
  embedding now uses `create_product_session(...)` or `open_product_session(...)`
  with an explicit provider; `pipy run --agent pipy-native` retains its separate
  compatibility runtime and CLI/archive behavior.

- The pipy-only model-visible `edit_diff` tool and its unified-diff
  implementation have been removed outright, with no alias, compatibility
  dispatch, or deprecation shim. `edit` is now the sole edit tool, matching
  Pi's seven-tool product manifest while retaining its existing path and trust
  policy.
- The pipy-only model-visible `truncate` tool has been removed outright, with
  no alias, compatibility path, or deprecation shim. Read excerpts, `bash`
  output, provider-visible tool results, and rendered previews retain their
  independent automatic bounds.
- The no-tool REPL has been retired. There is now one product REPL — the
  model-visible tool-loop session. The `--repl-mode` flag and the no-tool
  commands `/read`, `/ask-file`, `/propose-file`, and `/apply-proposal` (and
  their archive-side observation/patch-proposal events) are gone; the model uses
  `read`/`edit`/`write`/`bash` directly.
- The `--native-output json` one-shot flag has been removed. Automation callers
  use `pipy repl --mode json` (the full Pi-shaped session event stream) or
  `--print`/`-p` for final-text output; the removed flag now prints guidance
  naming `--mode json`. `pipy run` keeps its default human/exit-code behavior.
- The `--archive-transcript` transcript sidecar has been removed, along with the
  `pipy-session export` `--export-transcript`/`--include-transcript` reader (the
  export schema is bumped v1→v2). The native session tree is the transcript; use
  `/export` (or `pipy --export`). The removed flag prints guidance.
- The pipy-only `/template` wrapper command has been removed. Prompt templates
  are now invokable as their own `/<template-name>` slash commands (matching Pi,
  which has no literal `/template`).
- The pipy-only `/clear`, `/status`, `/help`, and `/theme` slash commands have
  been removed outright, with no deprecation aliases or notices. Pi has none of
  them; use the Pi equivalents `/new`, `/session`, and `/hotkeys`, and select a
  theme from the `/settings` dialog. This follows pipy's no-deprecation policy
  (no users yet, private until Pi parity — see `AGENTS.md`); the brief
  `/clear`→`/new`/`/status`→`/session` deprecated aliases and the `/help`→
  `/hotkeys` alias introduced earlier in this cycle are gone. The
  `--theme`/`--no-themes` load flags and `PIPY_THEME` are unchanged.

### Changed

- The `read` tool now follows Pi's `read` (`4df157433`). It takes optional
  1-indexed `offset` and `limit` parameters, returns up to 2000 lines or
  50 KB, and ends a cut result with Pi's notice, such as
  `[Showing lines 1-512 of 901 (50.0KB limit). Use offset=513 to continue.]`
  or `[4 more lines in file. Use offset=7 to continue.]`. Before, it
  stopped at 200 lines / 8 KB without saying so: on a 901-line CSV the model
  took row 198 for the last row, and automatic compaction kept that wrong
  fact (DF1). A first line over 50 KB points at a `sed | head -c` command,
  and the tool-row header shows the requested range (`read a.csv:513`).
  - Files over 256 KB, non-UTF-8 and binary files, and files with
    secret-shaped content now read like any other file (invalid bytes become
    U+FFFD), as in Pi. `@file` references read through the same tool, so
    they change the same way.
  - Not ported: images (jpg, png, gif, webp, bmp) return an error rather
    than an attachment (READ-IMG), and paths still follow pipy's
    workspace/read-root policy with `.git`, `.gitignore` and generated-file
    refusals (READ2). `offset`/`limit` are integers (Pi: numbers).
- Switching the model (`/model`, Ctrl+P, RPC `set_model`, extension
  `setModel`) now keeps the conversation, as Pi `setModel` does. The next
  request replays the same history to the new model. Before, the switch
  cleared provider-visible history, so the new model answered without any
  earlier context while a later resume of the same session still had it.
  Usage totals still restart per model. Found by the DF1 live dogfooding run.
- OpenAI Responses requests with a thinking level now send Pi's
  `reasoning.summary: "auto"` and ask for the encrypted reasoning item
  (`include: ["reasoning.encrypted_content"]`). This applies to every
  `openai-responses` row (OpenAI, xAI, Copilot, custom); Azure and Codex are
  unchanged. Chat Completions rows whose `compat.supportsReasoningEffort`
  resolves false no longer send `reasoning_effort`, as in Pi.
- `just catalog-drift` also compares each row's static request headers.
- Built-in rows the first catalog drift check flagged now carry Pi's values
  (Pi `4df157433`):
  - Mistral Large, Devstral Medium and Mistral Small: cost, context window and
    max tokens;
  - Gemini 2.5 Pro on Google and Vertex: cost and context window;
  - OpenRouter GPT-5.1 Codex: cost and thinking map;
  - `openai-completions/gpt-4.1`: context window.

  Mistral Small is now a reasoning model. It offers `high`, and off sends
  `reasoning_effort: "none"`. Mistral `reasoning_effort` now follows Pi: a
  level is clamped to the model's levels before it is mapped. OpenRouter GPT-5.1
  Codex offers low, medium and high, and thinking cannot be switched off.
- Session cost now comes from the selected model's catalog row, priced with
  Pi's `calculateCost` (`4df157433`), so Claude and every other priced model
  show a cost. Before, only Codex `gpt-5*` had a hard-coded price. `models.json`
  `cost` overrides apply, and `cost.tiers` (Pi's request-wide long-context
  rates) is accepted on custom models and overrides; built-in rows get tier
  data with the catalog sync. Cached input is no longer charged at the full
  input rate, and reasoning tokens are no longer charged on top of output.
  Gemini thinking tokens now count as output, and cache reads are read from
  Gemini, Chat Completions (OpenAI-compatible, OpenRouter, Cloudflare), Mistral
  and Responses cache-write counters the way Pi reads them.
- The footer cost follows Pi: `$0.123` when there is a cost, nothing at zero,
  and `$0.123 (sub)` on a subscription login (OpenAI Codex, Anthropic or
  GitHub Copilot OAuth, or an extension OAuth provider declaring
  `is_subscription=True`). The `(api)` label is gone. RPC `get_session_stats`
  reports the same token totals and cost instead of zeros.
- Skills, prompt templates, custom commands, global extensions and
  `models.json` now use the same global config root as settings and context
  files: `PIPY_CONFIG_HOME`, `${XDG_CONFIG_HOME}/pipy`, then `~/.pipy` when it
  exists, then `~/.config/pipy`. Before, they skipped `~/.pipy`, so skills in
  `~/.pipy/skills/` never loaded.
- Skill roots follow symlinks like Pi. A skill directory or file symlinked into
  `~/.pipy/skills/`, `~/.agents/skills/`, a `--skill` path, or a trusted
  project's `.pipy/skills/` or `.agents/skills/` now loads from wherever it
  points, and a symlinked skills root is followed too. Template and command
  stores keep their containment guard.
- Context files follow symlinks like Pi, including a link to a file outside
  its directory. Context files load without project trust, so treat them as
  untrusted input (Pi `docs/security.md`).
- Provider defaults now mirror Pi's `defaultModelPerProvider`:

  | Provider | Default |
  |---|---|
  | anthropic | `claude-opus-4-8` |
  | google and google-vertex | `gemini-3.1-pro-preview` |
  | amazon-bedrock | `us.anthropic.claude-opus-4-6-v1` |
  | azure-openai | `gpt-5.4` |
  | openrouter | `moonshotai/kimi-k2.6` |
  | cloudflare | `@cf/moonshotai/kimi-k2.6` |
  | mistral | `devstral-medium-latest` |
  | openai-completions | `gpt-5.5` |

- Thinking now follows Pi's model rules:
  - A new session starts at the settings `defaultThinkingLevel`, or `medium`
    when that is unset, clamped to the startup model. Before, it started
    unset. A model switch clamps the carried level to the new model.
  - A level mapped to `null` is not offered. That includes `off` on models
    that cannot switch thinking off.
  - OpenAI Responses, Azure and Codex clamp an on-state level. An explicit
    `off` sends `reasoning.effort: "none"` (or the row's own off value).
  - Gemini clamps a level before mapping it.
  - Anthropic uses adaptive thinking only for rows with
    `compat.forceAdaptiveThinking: true`. Rows that cannot switch thinking off
    never get `thinking:{type:"disabled"}`.
- Existing catalog rows that Pi still ships now carry Pi's costs, context
  windows and thinking maps. The retired Codex GPT-5.4 row is removed.

- Custom commands, prompt templates, and extension commands can no longer be
  advertised in slash discovery or registered by an extension when their name
  collides with any built-in command. The reserved-name set now covers every
  built-in (`reload`, `tree`, `new`, `fork`, `session`, `compact`, `export`,
  `import`, `clone`, `resume`, `name`, `share`, `trust`, `scoped-models`,
  `hotkeys`, `changelog`, and the previously covered names) rather than a
  hand-maintained subset, closing an advertising gap where such a colliding
  name was still shown even though the built-in always ran instead. Runtime
  command dispatch is unchanged.
- Provider requests now carry an exact request-local advertised-tool snapshot.
  Serial `before_provider_request` tool transforms can only narrow the current
  detached definitions in their prior order, while `ctx.set_active_tools(...)`
  changes later provider iterations. Request construction and extension
  transforms route through a focused product adapter; public request formats
  and callback ordering are unchanged.
- Model-driven tool definition lookup, execution, and policy-error creation now
  flow through the synchronous canonical `AgentToolCapabilities` port. Product
  registry composition, CLI/run filters, active-tool changes, extension reload,
  workspace context, and executor construction live behind
  `NativeToolCapabilities`; scheduling remains sequential and public formats,
  extension ordering, persistence, and archive privacy are unchanged.
- Canonical agent-history compaction now lives in the dependency-neutral
  `native.agent.history` layer. The obsolete mixed
  `native.session_compaction` module and its unused no-tool compaction path are
  removed; product trigger policy, exact summary text, extension ordering, and
  durable session-tree writes remain owned by the native tool-loop session.
- Extension custom footers now receive live product-TUI `FooterData.onBranchChange(...)` callbacks that rebuild/repaint the footer on git branch changes; headless snapshots keep the safe no-op disposer.
- The native `google-generative-ai` provider now injects Pi's per-model
  `generationConfig.thinkingConfig`: a `thinkingLevel` enum (Gemini 3 Pro/Flash,
  Gemma 4) or a `thinkingBudget` token count (Gemini 2.5 family) with
  `includeThoughts: true` when thinking is on, and a per-model disabled config
  (no `includeThoughts`) when a reasoning-capable model runs with thinking
  off/unset — matching Pi's `google.ts` `streamSimpleGoogle`/`buildParams`.
  Non-reasoning models still omit `thinkingConfig` entirely.
- The native `google-vertex` provider now injects Pi's per-model
  `generationConfig.thinkingConfig` from `google-vertex.ts` (its
  `THINKING_LEVEL_MAP` variant) in both Express (api-key) and ADC (bearer) modes:
  a `thinkingLevel` enum for Gemini 3 Pro/Flash, a `thinkingBudget` token count
  otherwise (`includeThoughts: true` when on), and a per-model disabled config
  (no `includeThoughts`) when a reasoning-capable model runs with thinking
  off/unset. Catalog construction forwards the resolved
  `reasoning_effort`/`thinking_disabled`. It deliberately diverges from
  `google-generative-ai`: **no** `2.5-flash-lite` budget table (flash-lite falls
  into the `2.5-flash` branch → minimal `128`, not `512`) and **no** Gemma 4
  special-casing (Gemma is not a Vertex Gemini model).
- The native `azure-openai` provider now resolves its endpoint and deployment
  from Pi's config-source env vars: `AZURE_OPENAI_BASE_URL` (the base URL),
  `AZURE_OPENAI_RESOURCE_NAME` (used to build a default
  `https://{name}.openai.azure.com/openai/v1` base when no base URL is set),
  `AZURE_OPENAI_DEPLOYMENT_NAME_MAP` (a `modelId=deployment,...` map overriding
  the deployment name per model id), and the existing `AZURE_OPENAI_API_VERSION`
  — matching Pi's `resolveAzureConfig`/`resolveDeploymentName` precedence. The
  pipy-only `AZURE_OPENAI_ENDPOINT` env name was dropped for parity; provider
  availability now requires `AZURE_OPENAI_API_KEY` plus one of
  `AZURE_OPENAI_BASE_URL`/`AZURE_OPENAI_RESOURCE_NAME`.
- The native `anthropic-messages` provider now emits Pi's explicit
  `thinking: {type: "disabled"}` when a reasoning-capable Claude model runs with
  thinking off/unset, instead of omitting the `thinking` key — matching Pi's
  product path (`streamSimpleAnthropic` → `buildParams` `thinkingEnabled ===
  false`). Non-reasoning models still omit `thinking` entirely, and the
  `amazon-bedrock` adapter is unchanged (Pi omits thinking fields there rather
  than sending a disabled shape).
- Bare `pipy` and `pipy "<prompt>"` now launch the interactive product session
  like Pi (a bare positional prompt seeds the first message), while
  `auth`/`run`/`repl`/`config`/`install`/... stay reachable as subcommands. A
  bare token equal to a subcommand name dispatches that subcommand; quote it via
  `pipy repl "<word>"` or `pipy -p "<word>"` to send it as a prompt instead.

### Fixed

- An installed copy (`uv tool install .`) now ships `CHANGELOG.md` in the
  wheel, so `/changelog` and the startup "What's New" notice work outside a
  checkout. Before, both found no entries.
- Found by the DF1 live dogfooding run (`docs/acceptance/2026-09-29-df1-dogfooding.md`):
  - The `edit` and `write` diffs no longer corrupt the interactive screen. They
    were written raw to the terminal mid-turn, in raw mode, so the diff
    staircased across the editor and footer rows. They now render as a
    transcript row under the tool call.
  - Tool-call rows show `$ <command> (timeout Ns)` for `bash`,
    `$ edit <path>` and `$ write <path>` instead of an argument dump such as
    `$ bash(command="…", timeout=120)`. A `!` shell command no longer shows
    as `$ $ <command>`.
  - Escape and Ctrl-C on an OpenAI Codex WebSocket stream no longer freeze
    the frame for about three seconds. Cancellation now shuts the socket down
    before the WebSocket close handshake, so `Operation aborted` shows at once.
  - A refused `/model` switch (for example to the non-tool `fake` provider)
    no longer changes the footer's thinking level. It had published the
    refused target's level (`/model fake` showed `thinking off`) while
    requests kept the old one.
- `pipy repl --native-provider fake --native-model fake-native-bootstrap` no
  longer ends the first turn with `ProviderResult.model_id must match the
  request`. The REPL runs any `fake` selection on `fake-tools`, but it stamped
  requests with the raw `--native-model` flag. The REPL now takes the provider
  and model only from its resolved selection.
- The Pi comparison gates (`scripts/parity_checks/automation_pi_comparison.py`
  and `session_tree_pi_comparison.py`) run again. pi-mono dropped `tsx`, so
  both drivers now run from source with `node` and pi-mono's source resolver,
  as pi-mono's own scripts do (Node 22.19 or later). A missing Pi reference
  now reports `passed: false` and exits 2 instead of passing.
- Shift+Tab and the `/settings` "cycle thinking level" row now rebuild the
  provider with the new level. Before, the footer showed the new level while
  requests kept the effort the provider was built with.
- The footer's thinking segment follows Pi. A reasoning model shows its live
  level, or `thinking off`; a non-reasoning model shows none. The hard-coded
  `high` (Codex GPT-5) and `default` labels are gone.
- Thinking-level changes reach the session file in the order they took effect,
  including a level clamped by an RPC model switch.

- Seven conformance gates in `scripts/parity_checks/` had gone stale against
  refactors and crashed or failed before checking the product:
  `extension_package`, `project_trust`, `extension_chrome_widgets`,
  `session_tree`, `automation_rpc`, `settings_config` and `tui_workflow`.
  They run and pass again.
- Codex GPT-5.6 Sol now reports Pi's 272K context window, in the catalog
  and in the footer meter. It previously reported 372K. The footer meter now
  reads every built-in row's context window, formatted like Pi's footer.
  Claude Sonnet 4.5/5.x show `1.0M`; the old hardcoded value was `200k`.
- Shift+Tab no longer fails on a model that does not offer `off`.

- Cross-provider product-session reopens now project each durable tool-call and
  result pair to matching target-safe provider wire IDs while retaining raw
  canonical history and JSONL.

- The legacy score test now uses its installed interpreter directly under its
  isolated home, avoiding nested `uv run` calls that could change the shared
  development environment. Explicit `PIPY_PARITY_PYTHON` mode preflights Python,
  Pytest and both installed console scripts before running the real score checks.

- Compaction now generates a semantic summary of older whole-user groups and the
  prior summary using the current provider. Retained tool exchanges remain
  verbatim. Failed, cancelled or stale generation cannot publish a summary;
  automatic cancellation stops before the ordinary request, while stale automatic
  context closes the session safely. Summary output stays private and off the
  transcript. Even label/name/custom-message writes during automatic summary
  generation invalidate it and close the stale session. Summary tokens and cost
  are not yet included in session totals. Live-provider summary quality remains
  unverified. Branch summaries also retain one coherent provider binding when
  header callbacks change the active model. Manual `/compact` now settles queued
  input when summary work ends: steering and follow-up remain deliverable, while
  Escape/Ctrl-C restores pending text to the editor for explicit submission.
- Retained extension model controls can no longer let an older coding run restore
  discarded history, append messages to the replacement context, or charge its
  usage accumulator. A context change stops the stale session lifetime through
  existing exceptional cleanup. Accepted automatic compaction remains visible
  to the same request and subsequent tool-loop continuation.
- Repeated compaction now persists the exact retained boundary even after only
  one additional user group. Resume and branch replacement restore the destination
  summary separately from conversation groups, including duplicate custom/branch
  messages, while preserving current-run counters. Unmapped durable cuts refuse
  before mutation; accepted writes retain state-first failure behavior. Summary
  generation now uses the canonical semantic-summary path.
- `--mode rpc` `get_state` and `set_model` responses no longer report a
  fabricated `fake`/`fake-tools` provider selection when the session adapter is
  built without a provider. The underlying `ValueError` now reaches the RPC
  client as a real command error response, so a misconfigured session is no
  longer indistinguishable from a working one over the protocol.
- Package-manager git ref validation now rejects a malformed percent-escape
  outright instead of silently decoding it to replacement characters and
  validating the mangled result.

- Concurrent extension coding-session controls now serialize complete provider,
  durable session-tree, custom-render, and queued-input effects. Native tree
  id/parent selection, in-memory publication, labels/names, RPC snapshots, and
  JSONL append order now share one guard, as do all coding-input check/use paths.
  Terminal shutdown waits for effects accepted before close, then detaches the
  live generation and closes its outboxes/chrome exactly once; later completion,
  custom-entry, name, label, and custom-message calls raise
  `ExtensionCapabilityError` without changing provider/session/input state,
  while read-only final-tree views remain available.
- A live extension message can no longer be erased when
  `api.send_user_message(...)` or `api.send_message(...)` races the session's
  outbox drain. Live append and detach now serialize; rejected or retired queue
  handles silently keep the existing `None` return and accumulate nothing.
- Extension reload no longer clears live retained TUI chrome before activation
  and dynamic-flag validation succeed. Invalid flags or another rejected
  candidate now preserve the prior title, header/footer/widgets, indicator,
  terminal-input listeners, autocomplete providers, editor component, and
  hidden-thinking label; rejected candidate chrome never paints and no longer
  re-fires the retained generation's `session_start`, which previously appended
  duplicate registrations and rebuilt its editor. A reload now invokes exactly
  one replacement-generation `session_start` against the candidate before
  acceptance and before accepted staged custom messages become visible, then
  publishes one coherent flags/tools/renderers/hooks/providers/menu/chrome
  generation. The publication gate remains active through
  accepted staged delivery, two-phase route release, and gate drain—even while
  those paths invoke extension-visible sinks after the session commit unlocks—
  before chrome reconciliation. Retained active-tool and thinking controls now
  stay bound to their creating generation: stale, publication-pending, and
  post-run calls return `False` without changing tool visibility, thinking
  state, the session tree, persisted JSONL, or the footer. Thinking commits and
  durable entries also preserve one order under concurrent callers. Retained
  model controls now use the same generation, publication-gate, and terminal
  refusal boundary: provider/catalog construction is prepared outside the
  session mutex, the selection plus coding provider/history/usage commit is
  atomic under it, and footer/default persistence follows after unlock. A stale,
  gated, terminal, failed-construction, or superseded prepared model returns
  `False` without rebinding or persisting; a callable first released after
  teardown cannot construct a provider. If lifecycle, provider/catalog, or
  final chrome preparation then refuses the reload,
  non-staged, non-chrome lifecycle effects such as `notify` may already have
  occurred; candidate chrome is discarded and all candidate staged messages
  that the earlier reload path could expose are suppressed. This is part of the
  `session_start`-before-acceptance ordering change, not another behavior delta.
  Registrations it does not rebuild
  (including autocomplete, a custom editor, and the hidden-thinking label) are
  cleared, while custom-editor text returns to the built-in editor. Late
  retained writes to a rejected candidate's closed sink are ignored with their
  prior `None` return shape, while `on_terminal_input()` returns an inert
  disposer. Concurrent owner rotation during candidate-host publication now
  refuses before any generation/provider/tool/renderer write, preserving the
  newer live state while retiring the terminal candidate route and closing its
  chrome. Concurrent retained writes still cross accepted chrome reconciliation
  through a short effect-free ownership handoff; post-publication interrupts
  propagate after that reconciliation leaves the replacement explicitly live,
  without double close. Ordinary retained UI contexts now stay bound to their
  originating chrome handle, so writes through a retired handle are ignored
  instead of retargeting the replacement; terminal teardown invocation remains
  a separate follow-on.
- Extension activation APIs retained after successful activation or candidate
  rejection can no longer appear to register commands, shortcuts, hooks, tools,
  providers, flags, or renderers into dead candidate state. Late contribution
  registration now raises `ExtensionCapabilityError` at the call boundary,
  `(str, Enum)` names and hostile `str.__str__` overrides retain their exact
  underlying registration and `get_flag(...)` lookup value, and messages racing
  after the activation seal
  can no longer leak into (or mutate) the accepted frozen activation snapshot.
  Unexpected extension-controlled normalization/copy exceptions now fail closed
  to the registration family's bounded invalid reason and type-only diagnostic;
  the first failure remains recorded even when extension code catches the raised
  validation error, so this hostile case does not preserve exact pre-R1 reason
  behavior. Provider-only catalog scans now terminally finalize accepted hosts:
  staging, sends, and publication are inert, while guarded registration-time
  default flag reads stay available to detached provider factories that captured
  `api`; the catalog helper does not parse/apply CLI tokens, while live session
  activation still exposes parsed overrides. Rejected or abandoned activation
  disposal still clears flag values.
- Calling `unregister_provider(...)` with a non-string, empty/whitespace-only,
  or slash-containing provider name now records an `invalid_provider` activation
  failure and disables that extension, instead of silently staging or ignoring
  the malformed unregistration request.
- Escaped adapter exceptions no longer copy raw exception messages into the
  durable metadata archive or its Markdown summary. Those records retain only
  the bounded exception type and fixed lifecycle metadata, while the in-memory
  `RunResult` keeps its existing caller-facing failure detail.
- Registered tools omitted from the exact provider request can no longer reach
  extension tool hooks or execution when a provider returns them anyway. They
  now produce the normal balanced, budget-consuming `unknown tool` result with
  provider correlation and pipy request identities intact, without incrementing
  malformed-call or real-invocation counters or invoking extension custom
  renderers. A tool activated by an earlier call is not authorized later in the
  same provider response.
- Extension `deliverAs=nextTurn` custom context is now an identity-anchored,
  request-only overlay for exactly the next accepted run. It remains visible
  through every provider/tool iteration without entering canonical history or
  run results, hook prompt transforms cannot confuse it with equal text, and
  automatic compaction continues safely on durable history during the run.
- Valid model-selected tool executions that return error observations (for
  example read failures or timed-out shell commands) no longer count as
  malformed provider tool calls, so the product tool loop keeps feeding those
  observations back to the model instead of aborting after three such errors.
- Terminal color detection now uses truecolor RGB styling only when the
  terminal explicitly advertises it (`COLORTERM=truecolor`/`24bit` or a
  direct-color `TERM`), so ordinary `*-256color` sessions use Pi's 256-color
  fallback palette instead of displaying wrong chrome colors.
- Slash/local commands such as `/quit` now remain editable and submittable while
  a `!` shell shortcut or model-driven bash tool is streaming output, so
  long-running tests no longer trap the user in the product TUI.
- Raw terminal input now preserves UTF-8 prompt text in the product TUI and
  slash-menu editor, so non-ASCII characters such as `ö` no longer render as
  replacement characters or reach the provider corrupted.
- The interactive TUI now paints edge-to-edge at the true terminal width,
  matching Pi, removing the blank right-hand column. Full-row elements — the
  user-message and tool/bash background bands, the input-frame separators, and
  the bottom status line — now reach the final column instead of stopping one
  short. The input line keeps its one-column cursor-safety margin internally, so
  the hardware cursor still never lands in the last column.

### Changed

- Product TUI long editable prompts now soft-wrap inside the input frame instead
  of horizontally scrolling in one row. Cursor movement maps across wrapped
  rows, footer/status rows stay pinned, and long typed/pasted input plus resize
  are covered by real-PTY tests at 80x24 and 100x40.
- The pipy-only metadata-only `--resume RECORD` / `--branch LABEL` repl flags
  are retired: the native session tree is the product session source. The
  separate `pipy-session resume-info` archive utility is unchanged.

### Added

- Provider/model user documentation now covers listing models, provider/model
  selection, credentials, `models.json`, ds4, thinking/images metadata, and
  current provider follow-ons.
- Settings and keybindings user documentation now covers pipy's global/project
  settings files, reload workflow, common Pi-shaped fields and pipy
  divergences, key syntax, namespaced action ids, defaults, and customization
  examples.
- Session and compaction user documentation now covers the native product
  session tree, startup flags, `/session`/`/resume`/`/tree`/`/fork`/`/clone`,
  durable compaction, export/share pointers, and the separate `pipy-session`
  metadata/catalog utility.
- feat(extension-api): editor text helpers for command/shortcut contexts.
  Extensions can read the core prompt buffer, replace it, or paste literal text
  at the current cursor via `ctx.ui.get_editor_text()`,
  `ctx.ui.set_editor_text(text)`, and `ctx.ui.paste_to_editor(text)`. Headless
  reads return `""`; headless writes and pastes no-op deterministically.
- feat(extension-api): theme controls for command/shortcut contexts (rich-UI
  item E). Extensions can read and switch the chrome theme via `ctx.ui.theme`
  (the active `ChromePalette`), `ctx.ui.get_all_themes()` (`{"name", "path"}`
  per available theme, default first), `ctx.ui.get_theme(name)` (load a palette
  without switching; `None` when unknown), and
  `ctx.ui.set_theme(name_or_palette)` (`{"success", "error"}`), mirroring Pi's
  `theme`/`getAllThemes`/`getTheme`/`setTheme`. Reads are ambient (the global
  package theme registry plus `PIPY_THEME`/the chrome store) and work
  deterministically even headless; `set_theme` requires a live UI and returns
  `{"success": False, "error": "UI not available"}` headless without mutating
  process state, while a live call reuses the `/settings` `select_theme`
  mechanism so the next frame repaints. `get_all_themes()` keeps Pi's
  `{name, path}` shape but `path` is always `None` (the session theme registry
  retains only `name -> palette`; package theme file paths are not exposed to
  extension code).
- feat(extension-api): rich message renderers — slice C. A
  `register_message_renderer` renderer may now return a themed component via a
  required second `(data, ctx)` parameter (a `MessageRenderContext` with
  `custom_type`/`data`/`expanded`/`width`/`theme`); the component is committed
  SGR-preserving with no forced `[custom_type]` label, render-once at the
  append-time width, and fail-soft to the plain path. A 1-arg `renderer(data)`
  (including the capture-default idiom) keeps its existing plain-text behavior;
  the context parameter must be required (`def render(data, ctx)`, not
  `ctx=None`). The rendered body is live-only and never archived. Active-branch
  custom entries now replay into startup-opened TUI sessions, including
  `--session`/`--continue`/`--resume-session` opens, without mutating the
  session file. `ctx.send_message` / persisted `CustomMessageEntry` values
  now render through registered message renderers when present, receiving a
  Pi-shaped payload with `customType`, `content`, `display`, and `details`,
  while no-renderer cases continue to display stored content. Deferred:
  streaming `deliverAs`/`triggerTurn` follow-ons beyond the shipped idle and
  queued paths.
- feat(extension-api): persistent chrome widgets (set_widget/set_header/
  set_footer/set_title/set_working_indicator) — slice B. Extensions can pin an
  above/below-editor widget, an exclusive custom header and footer (with git
  branch via `FooterData`), the terminal title, and a custom working indicator;
  chrome re-renders width-reactively, falls back fail-soft, disposes components
  on replace/clear/reload, and renders live from `session_start` in an
  interactive TTY.
- Extensions can render their own tool call/result rows (`render_call`/
  `render_result`) with themed color.
- Discovered skills are now advertised in the tool-loop system prompt when the
  `read` tool is available, matching Pi's skill model: each skill contributes an
  `<available_skills>` entry (name, description, and absolute location), and the
  model loads a skill's body on demand via the `read` tool. Each skill's parent
  directory is added to the read-only reference roots so the model can read skill
  bodies (including global skills outside the workspace). The `/skill` command is
  kept, and the archive-safe skill metadata (path label, sha256, byte length,
  truncated, name) is unchanged.
- Theme selection now lives in the `/settings` dialog as a theme row + picker
  (matching Pi, which has no `/theme` command); the chosen theme persists through
  settings and re-colors the chrome on the next frame.
- Python extensions can now register custom session-entry renderers with
  `api.register_message_renderer(...)`; command and shortcut handlers can call
  `ctx.append_entry(...)` to persist JSON-safe `custom` entries in the native
  product session tree and render them in the product TUI or captured-stream
  diagnostics without starting a provider turn.
- Python extension command/shortcut contexts now expose simple Pi-shaped UI
  primitives: `ctx.ui.select`, `ctx.ui.input`, `ctx.ui.confirm`,
  `ctx.ui.set_status`, `ctx.ui.set_working_message`, and
  `ctx.ui.set_working_visible`. Interactive product-TUI runs use simple
  overlays, live status rows, and sticky provider-turn working controls;
  headless runs return cancel/default values without blocking.
- Python extensions can now register dynamic `pipy repl` tool-loop CLI flags
  with `ExtensionFlag`; parsed values are available to extension commands,
  shortcuts, hooks, and tools through `ctx.flags`.
- Python extensions can now participate in live product-session operations:
  `user_bash` hooks may block, rewrite, exclude, or synthesize `!`/`!!` shell
  shortcut results; `before_provider_request` hooks may transform bounded
  provider request fields and narrow model-visible tools for the current
  request; `session_before_switch`, `session_before_fork`,
  `session_before_compact`, and `session_before_tree` hooks may gate stateful
  session operations; and safe command/shortcut/pre-turn contexts expose
  `ctx.set_active_tools(...)`, `ctx.set_model(...)`, and
  `ctx.set_thinking_level(...)` through the native provider/session/tool
  boundaries. The new live-session parity gate is
  `scripts/parity_checks/extension_live_session_conformance.py --json`.
- Pi-shaped per-run source-loading flags for `pipy repl`: `--extension`/`-e`,
  `--no-extensions`/`-ne`, `--skill`, `--no-skills`/`-ns`,
  `--prompt-template`, `--no-prompt-templates`/`-np`, `--theme`, and
  `--no-themes`. Explicit CLI paths are temporary session sources that load
  before workspace/global/package defaults, survive matching `--no-*`
  discovery cutoffs, and override persisted `+/-pattern` resource filters while
  keeping `enable_skill_commands=false` as a hard skill-command disable.
- Native product export/import/share and self-update planning:
  - `/export` writes a self-contained HTML export of the full native session
    tree; `/export <path.jsonl>` writes the active branch as a linearly
    re-chained portable JSONL file.
  - `/import <path.jsonl>` copies a portable JSONL file into the native session
    store and resumes it after confirmation; `--yes` is accepted for
    noninteractive command scripts.
  - `pipy --export <session.jsonl> [output.html]` exports an existing native
    session file to HTML and exits.
  - `/share` uploads the HTML export as a secret GitHub gist through a stdlib
    GitHub API boundary using `GITHUB_TOKEN`/`GH_TOKEN` or `gh auth token`.
  - `pipy update self|pipy [--force] [--dry-run]` plans install-method-aware
    self-update commands for `uv tool`, `pipx`, `pip`, and user `pip`, while
    unknown/development installs and unconfigured package names fail safe with
    manual instructions.
  - New gate:
    `scripts/parity_checks/export_distribution_conformance.py --json`.
- Pi-style extension **package manager CLI** for local-path and managed git
  package sources ([docs/extension-api.md](docs/extension-api.md)): `pipy
  install <source> [-l]`, `pipy remove`/`pipy uninstall <source> [-l]`, and
  `pipy list` record and report package sources in a `packages` array in user
  `<config>/settings.json` or project `<cwd>/.pipy/settings.json` (with `-l`),
  preserving object-form `{source, ...}` entries. Supported git sources clone
  into pipy's managed package cache (`<config>/git` for user scope,
  `<cwd>/.pipy/git` for project scope), `pipy update --extensions`, `pipy
  update --extension <source>`, `pipy update <source>`, and bare `pipy update`
  refresh managed git packages through bounded fetch/reset, and local-path
  package updates are skipped as no-ops. `pipy config <enable|disable>
  <skill|prompt|theme|extension> <name>` writes Pi-shaped `+pattern`/`-pattern`
  resource filters without deleting discovered resources. PyPI/npm,
  `git+...`, credentialed URL userinfo, and ambiguous unsupported remote
  schemes fail closed; a missing path fails closed, removing an unconfigured
  source exits non-zero, a corrupt settings file is never overwritten, and no
  package lifecycle scripts run.
- Pi-style extension **package runtime composition**: installed local-path and
  managed git packages now contribute skills, prompts, themes, and Python
  extensions to a session through discovery
  ([docs/extension-api.md](docs/extension-api.md)). A package declares its
  resources in an optional `pipy-package.toml [resources]` table (mapping Pi's
  `pi.{extensions,skills,prompts,themes}`) or via convention subdirectories.
  Contributed resources are discovered at lowest precedence (a workspace/global
  resource wins a name collision), are name-deduped first-wins, and honor both
  the global `pipy config` `+pattern`/`-pattern` filters and a package's own
  object-form `{source, skills, prompts, themes}` filters. Runtime startup never
  clones or fetches git sources; it only reads already installed cache paths and
  preserves user/project cache scope when resolving configured git packages.
  This adds file-based chrome themes: a package theme `.toml` becomes
  selectable with `/theme <name>` and re-colors the chrome. `pipy config` lists
  package-contributed resources, and `/reload` re-discovers them. Package source
  paths and resource bodies never enter the default metadata archive. Remote
  PyPI/npm package installation remains deferred pending a broader supply-chain
  policy. See the example package `docs/examples/packages/demo-pack/`.
- Pi-style session startup flags and an interactive session picker for the
  native product session tree ([docs/session-tree.md](docs/session-tree.md)):
  - new startup flags `--session-id <id>` (open the native session with this
    exact id, or create one carrying it), `--session-dir <dir>` (native session
    store root override — the separate `$PIPY_SESSION_DIR` metadata-archive root
    is never reused for it), and `-n`/`--name <name>` (name the session at
    startup), alongside the existing `-c`/`-r`/`--session`/`--fork`/
    `--no-session`.
  - Pi mutual-exclusion errors: `--fork` and `--session-id` each conflict with
    `--session`/`--continue`/`--resume-session`/`--no-session`.
  - cross-project `--session <partial-id>`: a partial id that matches only a
    session in a different project prompts to fork it into the current
    workspace, aborting cleanly if declined.
  - `/resume` opens an interactive picker overlay on a TTY — type to search,
    `Tab` toggles current-project/all-projects scope, `Ctrl+P` the path column,
    `Ctrl+S` the sort, `Ctrl+N` named-only, `Ctrl+R` renames, `Ctrl+X` deletes
    after a `[y/N]` confirmation (the active session is protected), Enter opens,
    `Esc`/`Ctrl+C`/`Ctrl+D` cancel. It renders inline (no alternate screen),
    repaints on resize, runs no provider turn, and sanitizes user-controlled
    names/paths against terminal escape injection. `-r` opens the same picker at
    startup on a TTY; a non-TTY stream keeps the deterministic listing plus the
    `named`/`rename`/`delete --yes` subcommands and continues the most recent
    session.
  - a Pi comparison gate (`scripts/parity_checks/session_tree_pi_comparison.py
    --json`) runs the canonical tree workflow against Pi's real `SessionManager`
    and asserts matching name, branch/leaf chains, fork semantics, and durable
    reconstruction; the extended `session_tree_conformance.py` proves the new
    flags and picker rows/actions through the product paths.
- Pi-style headless automation surfaces for the product tool loop, through
  pipy-owned stdlib boundaries with no new runtime dependency
  ([docs/automation-rpc.md](docs/automation-rpc.md)):
  - `pipy repl --mode json "<prompt>"` runs one non-interactive turn and emits
    the native session header line followed by the full Pi-shaped session event
    stream (`agent_start`/`turn_start`/`message_start`/`message_update` with a
    `text_delta` `assistantMessageEvent`/`message_end`/`turn_end`/`agent_end`
    and `tool_execution_*`) as strict LF-only JSONL on stdout; diagnostics stay
    on stderr. Full assistant/tool/bash content is emitted like Pi; auth
    secrets/tokens are never emitted.
  - `pipy repl --print`/`-p "<prompt>"` prints only the final assistant text to
    stdout (Pi `-p`); failures go to stderr with a non-zero exit.
  - `pipy repl --mode rpc` starts a long-lived stdin/stdout JSONL protocol with
    Pi's command names: async `prompt` (correlated success then streamed
    events); `steer`/`follow_up` (queued during an active run and delivered as
    the next run after it settles, one message per turn boundary
    steering-then-follow-up, each observable via `queue_update` and counted in
    `pendingMessageCount`) and `abort` (cancels the active
    run; queued steering for that run is discarded) — a documented pipy boundary
    over Pi's in-turn injection; `bash` (on a worker thread; `abort_bash` errors
    while a sandboxed bash is in flight rather than falsely claiming a cancel);
    `get_state`/`get_messages`/`get_session_stats`/
    `get_last_assistant_text`, `set_session_name`, and queue-mode commands;
    model/thinking commands are accepted and reflected in `get_state`/events but
    do not yet switch the live provider or thread the thinking level into the
    running provider request (a documented follow-on); and well-formed error
    responses for unimplemented commands. All 29 Pi RPC command types are
    accepted; unknown commands and unparseable lines return well-formed error
    responses, never a crash. The native session
    tree is the introspection source; events derive from the real tool-loop
    run, not a parallel model.
  - The legacy metadata-only `--native-output json` on `pipy run` is deprecated
    in favor of `--mode json`; its `--help` now points there.
  - The session event grammar matches Pi's: after `turn_start` the user
    message emits its own `message_start`/`message_end` pair before the
    assistant message begins.
  - Gated by `scripts/parity_checks/automation_rpc_conformance.py --json` and
    `tests/test_native_automation_*.py`, plus a deterministic Pi-vs-pipy
    comparison (`scripts/parity_checks/automation_pi_comparison.py --json` with
    `scripts/parity_checks/pi_faux_event_driver.mts`) that drives the real local
    Pi and pipy with offline providers and asserts matching normalized event
    order/discriminators, assistant text + delta concatenation, `agent_end`
    semantics, and durable session-tree reconstruction.
- Pi-style interactive TUI/editor workflow depth for the product tool-loop
  terminal (`pipy repl --agent pipy-native --repl-mode tool-loop`), all through
  pipy-owned stdlib boundaries with no new runtime dependency and the inline
  (no-alternate-screen) contract preserved:
  - `@` file picker with Pi exact/prefix/substring ranking (not fuzzy) over a
    bounded, `.git`/ignored-aware workspace walk, and general Tab path
    completion (prefix-match, dirs-first, `~/` expansion, space-quoting) that is
    a no-op in prose.
  - Local `!`/`!!` shell shortcuts reusing the real bash execution boundary,
    with a bash-mode input affordance, context (`!`) vs no-context (`!!`)
    recording, and Escape cancellation of a running command.
  - `Shift+Tab` thinking-level cycling (off→minimal→low→medium→high, clamped to
    model reasoning support, recorded as a `thinking_level_change` native-tree
    entry) and `Ctrl+P`/`Shift+Ctrl+P` model cycling over the scoped/available
    set.
  - `Ctrl+O` tool-output expansion and `Ctrl+T` thinking-block fold as renderer
    view flags (the thinking fold persisted to `hideThinkingBlock`).
  - Queued steering / follow-up during active turns (`Alt+Enter` follow-up,
    `Alt+Up` restore-to-editor), a pending-messages region, steering-then-
    follow-up drain order, and steering interruption via the existing cancel
    token.
  - Clipboard image paste (`Ctrl+V`, owner-only temp file under an image
    reference root) and terminal drag-drop file references; image bytes never
    reach the metadata archive.
  - A `/scoped-models` multi-select overlay defining the Ctrl+P cycle set, new
    `/settings` actionable rows (tool-output/thinking folds, thinking-level
    cycle, scoped models), and startup hints + `/hotkeys` advertising every
    binding.
  - The terminal-native mouse-selection invariant: the renderer never enables
    xterm mouse tracking, so click-drag selection over scrollback keeps working.
  - New gate `scripts/parity_checks/tui_workflow_conformance.py --json` drives
    the real product PTY path and proves all of the above (plus non-TTY
    fallbacks and archive privacy) deterministically.
- User-facing terminal setup and tmux setup docs now cover pipy's inline TUI,
  modified-key expectations, bracketed paste, file/image drops, clipboard
  behavior, scrollback, and common platform caveats.

### Fixed

- A `/…` slash command or `!…` bash shortcut submitted with Enter mid-turn now
  runs locally (matching Pi's editor `onSubmit`): it interrupts the turn and
  dispatches through the normal local-command path instead of being steered to
  the model. Only ordinary prose becomes a steering message, so the queue lanes
  hold prompt text exclusively.
- Queued steering/follow-up messages that begin with `/` or `!` (including an
  `Alt+Enter` follow-up or an RPC `steer`/`follow_up`) now reach the model
  verbatim when the queue drains.
  Previously a queued line starting with a slash-command or `!`-shell prefix was
  re-interpreted as a local command on delivery and silently dropped from the
  conversation; drained messages are provider-visible prompt text and bypass
  local-command dispatch (they still resolve any `@file`/`@image` references).
- Moving the caret (`←`/`→`/`Home`/`End`) now dismisses the `@`/path completion
  popup. Previously the popup stayed anchored to the caret offset where it
  opened, so accepting after a move spliced the candidate at a stale offset and
  duplicated/corrupted the active token; it reopens on the next edit.
- Aborting (Escape/Ctrl-C) or restoring (`Alt+Up`) while a queued turn is
  draining now brings the remaining queued prompts back to the editor. Once a
  turn settled (or steering promoted), the queue moved into an internal drain
  that the restore path ignored, so the not-yet-delivered prompts stayed hidden
  and kept auto-submitting to the model after the cancellation; they are now
  restored along with the steering/follow-up lanes.
- `Ctrl+V` clipboard-image reads are bounded and isolated: the helper's stdin is
  `/dev/null` and the read enforces a wall-clock deadline, so a misbehaving
  clipboard tool (one that hangs or never closes its output) can no longer
  freeze the editor or consume terminal keystrokes.
- Tab path completion no longer offers ignored/generated entries (e.g.
  `node_modules/`) or symlinks escaping the workspace for workspace-relative
  directories, matching the `@` picker and the read policy; explicit
  absolute/`~/` navigation the user points Tab at is still listed as-is.
- OpenAI-Codex streams now use a configurable 300-second header/body idle
  timeout by default instead of the former hard-coded 60-second socket timeout.
  Recognized connection, timeout, reset, and truncated-stream failures become
  sanitized provider failures, while deliberate cancellation remains immediate
  and non-retryable.
- OpenAI-Codex now retries bounded transient HTTP and transport failures across
  the complete request-plus-stream attempt, with cancellation-aware exponential
  backoff and capped `Retry-After` support. Retries stop before replay once any
  provider event is parsed, preventing duplicate visible text, reasoning, tool
  calls, or tool effects.
- OpenAI-Codex now honors `transport: auto|sse|websocket` with a real Responses
  WebSocket path, Pi-shaped pre-event SSE fallback, WebSocket connect timeout
  settings, auto-mode fallback memory, and no post-event fallback or replay.
- The parity runner now records child-attempt start/finish events, distinguishes
  runner timeouts from signal exits, and narrowly retries a legacy raw
  `pipy: The read operation timed out` child tail only when no branch, HEAD,
  ref, or worktree progress occurred.

## [0.1.0] - 2026-06-03

### Added

- Pi-style settings/config/keybindings system for the native runtime:
  - Layered `settings.json` (global `<config>/settings.json` on the
    `PIPY_CONFIG_HOME` → `${XDG_CONFIG_HOME}/pipy` → `~/.config/pipy` chain, plus
    project `.pipy/settings.json`) with Pi migrations, one-level deep merge with
    project precedence, CLI/env overrides, parse-error isolation, and
    field-scoped lock-guarded writes that preserve unknown keys.
  - `keybindings.json` with the default editor/app binding table (single key
    spec or array of alternatives), legacy-name migration, malformed-file
    fallback to defaults, and `/hotkeys` rendered from the resolved manager.
  - Settings drive `defaultProvider`/`defaultModel`, `theme`, `quietStartup`,
    `promptHistory.enabled`, and `autocompleteMaxVisible` at startup; `/settings`
    reports the resolved configuration.
  - System-prompt inputs: `--system-prompt`, repeatable `--append-system-prompt`,
    `SYSTEM.md` / `APPEND_SYSTEM.md` auto-discovery, and `--no-context-files`/
    `-nc`.
  - `retry.*` feeds the provider HTTP retry policy and `compaction.enabled`
    gates auto-compaction.
  - Scoped models: `enabledModels` + `/scoped-models` (view/set/clear/cycle) and
    Ctrl+P forward cycling.
  - Resource enablement via `pipy config` (`-pattern`/`+pattern` over
    `skills`/`prompts`/`themes`/`extensions`) and `enableSkillCommands`.
  - `/reload` re-reads settings, keybindings, resources, and theme.
  - `/changelog` and the `--version` surface.
- Provider/model catalog closeout for the native runtime:
  - Catalog-backed provider construction now covers the OpenAI-compatible Chat
    Completions family, implemented catalog-constructed non-completions
    families, `pipy run` one-shot construction, and startup
    `--native-provider`/`--native-model` resolution through the shared resolver.
  - Extension-registered providers now contribute temporary per-run catalog
    rows: they appear in `--list-models`, resolve at startup when the extension
    is loaded, switch via `/model`, recompute on `/reload`, and construct
    through the extension `ProviderPort` factory without persisting package or
    catalog state.
  - The provider catalog conformance gate covers Verification-Plan items 1-25
    with deterministic fake HTTP/product-path checks and no network access.
- True active-turn provider-request cancellation for the native tool loop:
  Escape and Ctrl-C each thread a per-turn `CancelToken`
  (`pipy_harness.native.cancellation`) into `ProviderPort.complete(...)` that
  shuts the live `urllib`/SSE connection down — during the header wait or the
  body/stream read — so the worker's blocking read raises
  `ProviderCancelledError` instead of finishing the request; the worker is then
  best-effort joined and the loop renders Pi-style red `Operation aborted`
  without appending an assistant/tool observation. The socket-shutdown read
  path tolerates the `http.client` `_close_conn` shutdown race (a concurrent
  `fp = None` surfacing as `AttributeError`) by mapping it to cancellation only
  when the token is cancelled, so an aborted body read cannot leak a spurious
  provider error.
- Python SDK/headless embedding documentation for `pipy_harness.sdk`, including
  the current one-shot in-process surface, fake-provider default, current limits,
  and relationship to planned JSON/RPC automation.
