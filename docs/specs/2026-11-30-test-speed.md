# Full-suite profile on six workers

The development setup uses CPython 3.15.2 on an arm64 Mac. The baseline is
`cc967929`. Each sample runs the full tier with six workers and the existing
`loadfile` distribution. The slot wait is outside the wall clock.

```sh
~/projects/agent-stuff/tools/heavy-slot/bin/heavy-slot -- /usr/bin/time -p \
  just test-full -n 6 --durations=80 --junitxml=../logs/RUN.xml \
  > ../logs/RUN.log 2>&1
```

Use a distinct RUN name for each sample. Pytest's duration list ranks
individual setup, call and teardown phases. The file and test rankings below
sum all three phases across every JUnit testcase, including failed cases.
Worker seconds overlap. A file's total shows how much work one worker must
finish together under `loadfile`.

## Wall time

| Full tier | First run | Repeat | Mean |
| --- | ---: | ---: | ---: |
| Baseline | 557.51 s | 478.47 s | 517.99 s |
| Revised | 466.34 s | 428.55 s | 447.44 s |

The two-run mean fell by 70.5 s (13.6%). User CPU time was
1722 / 1529 s before and 1261 / 1096 s after. Both
pairs used the same shared Mac, locked dependencies, PATH (ripgrep 15.2) and
worker count. Each pair began with a cold checkout-local Python bytecode cache.
The repeat reused the cache. Other jobs shared the host.

## Baseline profile

The first run took 557.51 s wall for 21,634 collected items across 680 test
files. Pytest reported 21,420 passed, 188 skipped, 26 failed and 685 teardown
errors. The sandbox denies process inspection during module teardown and both
docs preview refreshes time out.

| Slowest files (first baseline ranking, under `tests/`) | Before 1 / 2 (s) | After 1 / 2 (s) | What runs |
| --- | ---: | ---: | --- |
| `durable/test_tool_interrupted_sdk.py` | 142.2 / 84.7 | 77.8 / 75.3 | Real child processes for crash cuts and cold SDK reopen |
| `test_docs_build.py` | 127.7 / 125.2 | 125.0 / 124.9 | Two live preview refresh deadlines |
| `durable/test_session_guard_comparison.py` | 126.9 / 130.5 | 106.0 / 106.6 | Paired recipes, including bounded non-progress of a broken registration |
| `durable/test_session_checkpoints_comparison.py` | 95.9 / 71.8 | 72.6 / 70.5 | Three-backend module fixture, mutation matrix and real CLI comparison |
| `durable/test_session_commit_comparison.py` | 93.6 / 108.2 | 58.9 / 57.8 | Real native positive and negative controls |
| `durable/test_session_deltas.py` | 75.3 / 94.3 | 105.9 / 87.9 | Parametrized mutations across Memory, SQLite and reopen |

| Slowest cases (first baseline ranking) | Before 1 / 2 (s) | After 1 / 2 (s) | Dominant phase |
| --- | ---: | ---: | --- |
| `test_native_negative_controls_through_actual_paired_recipes[registration]` | 77.2 / 77.5 | 77.1 / 77.6 | Call, negative control |
| `test_preview_mirrors_changes_reloads_config_and_cleans_up_child[2]` | 61.3 / 61.4 | 61.1 / 61.1 | Call, preview timeout |
| Same test, signal 15 | 61.3 / 61.4 | 61.2 / 61.1 | Call, preview timeout |
| `test_valid_native_mismatch_still_runs_real_mutant_controls_and_exits1` | 30.7 / 33.5 | 13.3 / 13.1 | Call, multiple actual processes |
| `test_actual_sdk_crash_cold_cli_interrupted_next_answer_and_reopen` | 23.1 / 11.1 | 10.2 / 9.1 | Module fixture setup, interrupted SDK and CLI |
| `test_actual_native_three_backends_match_pinned_session_with_closed_differences` | 21.8 / 11.5 | 13.5 / 13.3 | Three-backend fixture setup (19.4 s in baseline 1) |

The terminal PTY module took 34.3 worker seconds over all its cases.
Its slowest case took 4.1 s to drive a real terminal through long-input
wrapping, paste and cursor insertion. A fresh process importing only
`pipy_harness.native.durable.storage` initialized the interactive coding
session via `pipy_harness.runner`, the adapter package and its native adapter.
It also initialized providers through the native package's public re-exports.

Across the two baselines, summed file times were 3,183 and 2,703 worker
seconds. At six workers those totals alone require at least 531 and 451 s.
Only about 27–28 s of wall time remained for collection, reporting, uneven
scheduling and other overhead. That left more room to reduce work inside
real child processes than to redistribute whole files.

## Import changes

CPython 3.15's per-module `__lazy_modules__` declaration defers the native
package's re-exports, the native adapters in the adapter package, the interactive
product session in the SDK and the interactive adapters at CLI dispatch.
Each public name still resolves to its original owner. Earlier supported
Python versions execute the existing import statements eagerly.

A pilot exposed an implicit dependency in the generation comparator. Its
fixed recipe builds the OpenAI Chat Completions transport. The comparison
driver now imports that transport explicitly, so both a real producer and
a separate import-only attester report the same source hashes. The tool
comparison still checks exact equality of their module maps. The full tier
adds one regression that imports storage, resolves the durable SDK factory,
runs the durable CLI help path, then resolves the interactive re-exports in
a fresh isolated interpreter.

## Verification

Ten alternating fresh-interpreter samples per checkout gave median process
times of 401 → 60 ms for Storage, 464 → 236 ms for the durable SDK factory
and 495 → 321 ms for `pipy durable --help` through the Python CLI entry point.

The four full runs contain every original node ID. All four report the same
26 failed test IDs and 188 existing skips. The revised runs include the new
passing regression and one extra module teardown. All 685 original / 686
revised teardown errors report denied `ps` access. The failed calls cover
process-group cleanup, two local preview timeouts and the legacy parity score
(47/49). A separate run on the baseline reproduced the global-excludes
mismatch with ripgrep 16.0. These sandbox timings leave a green
outside-sandbox delivery gate outstanding.

Ten `pytest -n 4` repetitions passed the import regression and the real tool
producer versus fresh-attester equality check each time. Each module then hit
the sandbox teardown error. The routing suite also passed all 54 test bodies
on each of ten four-worker runs. The public import probe also passed on CPython
3.11 and 3.14. Fresh source-map checks covered creation, runtime, checkpoint,
generation, tools, completed projection, inspection, product, headless,
details, reporting and interrupted recovery.

The branch's `just check` passed Ruff, formatting and Mypy, then escalated
to the full suite with its default eight workers. Its PATH selected ripgrep
16.0. It reported the same 26 failed calls plus the reproduced global-excludes
case, with 686 teardown errors and 188 skips. The documentation build passed.
The check used a different worker count and is excluded from the timing pairs.

The sibling `logs/` directory holds each full JUnit report, the terminal
top 80 and all per-file and per-test TSVs under `before-{1,2}` and
`final-{1,2}`. The `after-{1,2}` logs are the superseded import experiment.

## Round 2

The reference checkout is `df697fa7` on the same arm64 Mac with CPython
3.15.2, pytest 9.0.3 and xdist 3.8.0. Each tier uses four workers and
`--dist=loadfile`. The branch's actual default gate escalates to full against
`origin/main` (`cc967929`). A separate clean-checkout default measurement
uses `--pipy-base=HEAD` to select the smoke set.

In the first full baseline JUnit, 21,635 cases account for 2,185.6 worker
seconds. Even perfect distribution would need at least 546.4 of its 575.0 s.
The 28.6 s balance also includes collection, worker startup and reporting.
Most of the available savings are inside test phases.

### Changes

- Storage and durable SDK children on CPython 3.15 resolve outer runner, agent
  loop and interactive SDK exports on demand. The durable CLI also defers
  interactive imports. The fresh-interpreter regression resolves public exports
  and checks that a kernel import leaves the runner unloaded.
- In the reopen storage contract fixture, each worker creates and closes a real
  empty SQLite database once. Each store starts from a separate file copy and
  opens its own connection and lock. Every commit still closes and reopens the
  store. The ordinary SQLite lane creates a database for each store. The two
  corruption matrices copy a closed, seeded store for each case, then execute
  the original SQL damage, real open and reader assertions on that copy.
- Checkpoint verification loads the recipe once per trace. The transport
  checks lowercase hexadecimal spelling by decoding and re-encoding it. The
  draft projector caches up to 256 short UTF-16 property spellings when
  classifying JavaScript array indices. Draft mutation cases reuse the native
  observations and edit separate copies.
- The guard recipe drives a synchronous lifecycle with owned threads. At final
  observation and cleanup it polls for completion immediately when all its
  actors have exited. A live actor retains the existing wait budget. The
  unmodified and mutant recipes still execute all steps and join their
  threads.
- Each test's native theme file uses its isolated home. Two HTTP test servers
  check for shutdown every 10 ms. The durable selection reuses the already
  resolved paths when selecting representative matrix cases. The controller
  sends file markers to tier workers together with the selection, so each
  worker can apply the same markers without scanning the repository. One oversized
  PNG parameter uses the ID `png-at-base64-limit` in place of its 14 MB
  escaped bytes. Its input, size threshold, MIME type and assertions are
  identical.

### Focused checks

Ten alternating fresh-interpreter samples per checkout (median wall time)
put the storage import at 57 → 26 ms, the durable SDK factory import at
214 → 163 ms and durable CLI help at 274 → 250 ms. Source-map probes
matched the reference for tool execution, generation, product, task
creation and runtime, checkpoint, completed, inspection and four headless
child routes. The registration mutant still started and reaped 144 recipe
threads. The terminal wait change applies after the recorded recipe steps.

The six changed test modules ran ten times each with four workers. Every
call passed. Each repeat of the SQLite module had four teardown errors
from the sandbox denying `ps`. The other five modules ran with both
pytest-plugin regression modules and reported seven such errors per
repeat. Full, default, durable and smoke routing plans matched the
reference, including partial selections and matrix representatives. The
per-file marker inventories also matched. All 259 updated digests in 29
manifests resolve to the changed source or parent manifest. A separate
44,444-input transport comparison returned the same bytes or the same
rejection type and message on both revisions.

### Paired runs

Each entry is the elapsed time reported by `/usr/bin/time -p` around
`just`, inside the heavy slot. Each checkout ran full, default and durable
in that order, then repeated the sequence. Both used the same locked
dependencies, local SSD, four workers and ripgrep 15.2. The first candidate
full run started with generated checkout-local bytecode cleared. All runs
used the host's ordinary pytest temporary directory unless specified.
Other jobs shared the machine, and focused checks overlapped some initial
reference runs. Queueing outside the slot is excluded.

| Gate | Before 1 / 2 (s) | After 1 / 2 (s) | Mean change |
| --- | ---: | ---: | ---: |
| Full | 575.01 / 647.69 | 682.97 / 594.73 | +4.5% |
| Default (full escalation) | 628.86 / 627.57 | 607.43 / 609.55 | -3.1% |
| Durable | 690.33 / 554.84 | 502.18 / 457.08 | -23.0% |

Durable saved 143.0 s on the two-run mean. The escalated default saved
19.7 s. Full took 27.5 s longer on average. These runs establish a durable
tier gain and leave the full-suite speed target open. The same 21,635 IDs
ran in every full and escalated-default sample, after matching the renamed
PNG parameter. Durable ran the same 11,710 IDs. All compared IDs retained
their pass, call failure, skip and teardown-error outcomes.

| Full-suite file (mean worker seconds) | Before | After |
| --- | ---: | ---: |
| `durable/test_session_guard_comparison.py` | 105.6 | 52.3 |
| `durable/test_sqlite_storage.py` | 80.7 | 61.3 |
| `durable/test_draft_tracker_comparison.py` | 46.9 | 37.9 |
| `test_native_mcp_http_content_coding.py` | 13.3 | 0.5 |
| `test_native_openai_chatgpt_sign_in.py` | 12.1 | 6.6 |
| `test_parity_probe_trust.py` | 11.9 | 51.0 |
| `test_docs_build.py` | 125.6 | 125.6 |

The registration mutant fell from about 77 to 25 s. Among the remaining
durable costs, the session delta and interrupted SDK files averaged 86.8
and 84.3 worker seconds after the change. The two preview deadlines
accounted for about 122 worker seconds per full run.

Full and escalated default reported 26 failed, 21,421 passed, 188 skipped
and 686 teardown errors in every sample. Durable reported 3 failed,
11,641 passed, 66 skipped and 299 teardown errors. The process-inspection
guard encounters sandbox-denied `ps`. Other failures exercise process
groups and signal cleanup, the two preview refreshes and the legacy parity
score (47/49). The measured PATH used ripgrep 15.2. The ripgrep 16
global-excludes failure recorded in round 1 did not occur in these pairs.

An AST comparison found all 380 original assert expressions in the six
changed test modules, plus three new ones. The fresh-interpreter export
probe passed on Python 3.11.15 and 3.14.10 with the locked dependencies.
The sibling `logs/` directory holds each JUnit report, its top 80 phases,
the `*-files.tsv` rankings and the cross-check of individual outcomes.

### Default smoke and verification

With a clean tree and `--pipy-base=HEAD -n 4`, the 13 smoke cases took
27.58 / 1.93 s before and 13.91 / 1.68 s after. Pytest itself reported
1.81 / 1.55 s and 1.59 / 1.47 s. Most of the first observation on each
side was outside pytest's reported interval, so the two-run wall mean is
a poor estimate of the usual smoke-only gain. All 13 calls passed each
time, with the same 11 sandbox-denied module teardowns.

The independent `just check` invocation used four workers, passed Ruff,
formatting and Mypy, and escalated to full. It returned the same 26 failed
calls and 686 teardown errors as the timing runs. The isolated-home and
SQLite contract fixtures also ran ten times with both sync and async
append on memory, SQLite and reopen. All 60 calls passed. The supervised
review process exited before reading the change because the sandbox
denied app-server initialization. Independent review and a green
outside-sandbox gate remain open.

In a profile of 102 session delta list-method cases, a reference run spent
9.74 of 19.80 s in 10,296 SQLite `execute` calls. The SQLite lanes commit real files,
and the reopen lane also exercises cold-reader assertions.

### Adjacent full-suite comparison

The conflicting wall times prompted one additional full comparison,
reported separately. Both warm checkouts ran sequentially inside one
heavy slot. Each used its own new pytest temp root on the same volume
(`PYTEST_DEBUG_TEMPROOT`), four workers, loadfile, JUnit and the top 80
durations. The revised checkout ran first.

| Revision | Wall time | Aggregate worker time |
| --- | ---: | ---: |
| `df697fa7` | 690.25 s | 2,679.9 s |
| Revised | 550.77 s | 2,128.7 s |

The revised checkout finished 139.48 s sooner (20.2%). Both reports
matched all 21,635 IDs and their individual outcomes from the primary
full runs. The primary two-run mean moved in the opposite direction
(+4.5%). The adjacent pair shows a full-suite gain under these conditions,
while the variation on this shared host leaves its usual size unresolved.
Raw reports are `../logs/adjacent-{reference,candidate}.{log,xml}`.

## Round 3

The reference checkout is `a2ad7e49` on atlas, an 18-CPU arm64 Mac, with
CPython 3.15.2 and ripgrep 16.0 on PATH. The suite has 23,174 test cases,
13,249 of them in the durable tier. Every run uses six workers,
`--dist=loadfile` and the heavy slot. Other pipy workers shared the host
(load average about 8).

### Where the time goes

A per-test probe compared wall time with the worker's own CPU time and the
CPU time of reaped child processes. It covered setup, call and teardown in a
separate, less loaded full run that took 449 s wall. Of its 2,650 worker
seconds, 880 were the worker's own CPU, 571 reaped children and 1,200
neither. Most of that remainder is SQLite waiting for `F_FULLFSYNC`. The
product connection sets `synchronous=FULL` with `fullfsync` and
`checkpoint_fullfsync` on macOS. On this machine's internal SSD one
`F_FULLFSYNC` took 4.91 ms. A profile of `test_session_deltas.py` spent
14.9 of 28.6 s in `sqlite3.Connection.execute`. In the first reference
run, the file sum was 3,297 worker seconds against 615 s wall. The largest file took 99 s, so
`loadfile` does not leave a long single-file tail. Splitting files would
not shorten the run.

Fixed waits that never end early accounted for most of the remaining
avoidable time:

- The durable TUI process harness joined its PTY drainer for 10 s after
  every clean exit. The harness kept a slave copy open to read the terminal
  mode afterwards, so the drainer never saw EOF. Seven cases spent about
  110 worker seconds there.
- `test_prompt_during_active_run_is_queued_observably` left its fake
  provider's 5 s block running. Teardown waited for it to expire.
- The eight checkpoint mutation cases each repeated the unmutated
  three-backend comparison, about 1.5 s each.

### Changes

- `TuiChild.exited()` waits for the child, reads the terminal mode from the
  slave copy (`final_mode`) and closes that copy. The drainer then reads
  the remaining PTY bytes and stops at EOF or EIO. The method asserts that
  the drainer stopped, which the previous fixed join did not check. The
  terminal-mode assertion compares the same post-exit mode.
- The queued-prompt RPC test ends with the abort, acknowledgement and
  `agent_end` sequence that the steer test already uses. Its assertions run
  first, unchanged.
- A module fixture in the checkpoint comparison runs the unmutated
  comparison once. It also checks that the comparison leaves both inputs
  unchanged and records their SHA-256 digests. Each mutation case first
  checks that the shared inputs still have those digests, then mutates a
  copy and expects comparison 1 as before. The comparison is a pure
  function of the two inputs. The first case still runs the full
  comparison itself. The session-checkpoints manifest pins the new test
  source.

### Paired runs

Each row alternates the reference and candidate checkouts in the same
heavy slot. Run 1 starts with the reference and run 2 with the
candidate. The default gate uses `--pipy-base=HEAD` on clean checkouts,
so both select the 13 smoke cases.

| Gate | Before 1 / 2 (s) | After 1 / 2 (s) | Mean change |
| --- | ---: | ---: | ---: |
| Full | 663.68 / 430.43 | 536.71 / 379.49 | -16.3% |
| Default (smoke) | 30.59 / 1.61 | 1.87 / 17.01 | n/a |
| Durable | 425.65 / 416.76 | 369.83 / 361.46 | -13.2% |

Pytest itself reported 1.76 / 1.41 s and 1.63 / 1.53 s for the smoke set.
The first default run in each pair spent 15–29 s outside pytest, so its
wall time does not reflect the smoke gate.

Summed worker time fell from 3,602 / 2,319 to 3,145 / 2,214 s in full and
from 2,285 / 2,239 to 2,155 / 2,109 s in durable. The changed files
account for about 132 of those worker seconds per full run, about 22 s
of wall time at six workers. Host load explains the rest of the wall
difference. Read the wall-time means as an upper bound for these
changes.

| File (full tier, worker seconds) | Before 1 / 2 | After 1 / 2 |
| --- | ---: | ---: |
| `durable/test_tui_process.py` | 74.1 / 71.0 | 14.4 / 11.7 |
| `durable/test_tui_step5.py` | 60.7 / 59.2 | 10.9 / 9.5 |
| `durable/test_session_checkpoints_comparison.py` | 83.8 / 67.9 | 64.7 / 52.6 |
| `test_native_automation_rpc.py` | 11.6 / 8.8 | 4.3 / 4.1 |

All eight full and durable reports have the same test IDs and outcomes.
Full reported 22,985 passed, 188 skipped and one failure, the ripgrep 16
global-excludes case described in round 1. Durable reported 13,183 passed
and 66 skipped. Each changed test file passed ten consecutive runs with
two workers.

### Temporary files on a RAM disk

The same candidate also ran with `TMPDIR` and `PYTEST_DEBUG_TEMPROOT`
pointing at an 8 GiB APFS RAM disk. There, one `F_FULLFSYNC` took 0.20 ms.
Code, SQLite settings and assertions were identical. Only the cost of the
physical flush changed.

| Gate (candidate) | Internal SSD 1 / 2 (s) | RAM disk 1 / 2 (s) | Mean change |
| --- | ---: | ---: | ---: |
| Full | 536.71 / 379.49 | 280.58 / 291.85 | -37.5% |
| Durable | 369.83 / 361.46 | 235.82 / 247.25 | -33.9% |

The RAM-disk reports have the same IDs and outcomes as the reference.
Summed worker time was 1,620 / 1,689 s in full and 1,356 / 1,419 s in
durable. These runs follow the paired runs rather than alternating with
them. The host load shifts above affect the comparison. Whether the gates
should use such a temp root is an open owner decision. Creating and
removing the volume is a host setup step outside the repository.

### Remaining costs

- `delta_ops._key` encodes every existing member key to UTF-16 whenever a
  new key is missing. A 4,096-key update is therefore quadratic. The six
  4,096-operation delta cases take about 2.3 s on Memory and 4.8 s on
  SQLite and reopen, about 24 worker seconds in all. If a key contains no surrogate
  or non-BMP character, only an identical string can have the same UTF-16
  units, so the scan can be skipped. The change affects product code and
  several hash-pinned manifests, so it is left for a separate slice:
  [delta key resolution](#delta-key-resolution) made it linear.
- Durable children for SDK, CLI and process cuts spend about 0.2 s importing
  and do real work after that. No idle wait was found there.
- The comparison scripts' recursive profile validation and deep copies
  dominate the remaining checkpoint comparison CPU.

## Round 4

Measured on 2026-12-29 on atlas (18 CPUs, CPython 3.15.3) with four workers,
`--dist=loadfile` and the heavy slot. Other jobs shared the machine. The
reference is `5bfda55e5`.

### Where the time went

The reference run spent 8,400 worker seconds in tests: 3,689 of the workers'
own CPU, 3,693 in child processes, the rest waiting. Four things stood out:

- **Drive flushes.** Each durable commit called `F_FULLFSYNC`. All processes of
  the machine queue for the same drive, so the cost grew with the load.
- **One compilation per test.** Each code mode test compiled `python.wasm`
  again, about 3 s of CPU, because its cache lived in the test's own directory.
- **Waits for something that never came.** Three tests stopped a run whose
  provider they held until after the stop, and always waited out the
  provider's 10 s limit. Two waited 11 s for a store lock. Six gave a script a
  deadline 5 s ahead and waited for it.
- **Ignored signals.** Started as `pytest &` from a script, 12 of 202 tests that
  interrupt a child failed at any load, after waiting up to 60 s each: the shell
  starts such a job with SIGINT ignored, and children inherit that.

### Changes

- `pipy_plain_fsync` runs the test process with `synchronous=FULL` and plain
  `fsync`, the product's setting on Linux. A lost cache flush only shows after
  a power loss, which no test produces; a SIGKILL loses nothing either way.
  Child processes and tests marked `product_flush` keep `F_FULLFSYNC`.
- `pipy_signal_defaults` lets child processes receive SIGINT again.
- Code mode tests share one compiled runtime per run. The tests of the cache
  itself keep their own.
- Provider holds end when the stop is recorded, and a held provider outlasts
  every wait of its test. Script deadlines and the sandbox timeout pass when
  the test moves the clock.
- Short stopwatches (`< 0.2 s`, `< 0.4 s`, `< 0.5 s`) became a patched product
  wait of 60 s that must not be reached.
- Comparison controls wait briefly only where the mutant must hang; the real
  scenarios keep their full limit. A copy of `docs/` for the coverage check
  leaves out the terminal recordings.
- `interrupted_cut_support` reads document revisions stored as changes. Two
  tests had failed on `main` since interrupted receipts are stored that way.

No test was removed, skipped or given a weaker assertion.

### Full runs

| One run each, `--pipy-tier=full`, four workers | Before | After |
| --- | ---: | ---: |
| Wall time | 2,372 s | 1,924 s |
| CPU time (user + system) | 8,270 s | 6,298 s |
| CPU of child processes | 3,693 s | 2,238 s |
| Load average at start / end | 18 / 17 | 52 / 34 |
| Test cases | 33,139 | 33,142 |
| Passed / skipped / failed | 33,102 / 29 / 8 | 33,110 / 29 / 3 |

The wall times are not a clean comparison, because the machine was about twice
as busy in the second run; the CPU times are. Every case of the first run is in
the second one, and the same 29 are skipped. The three new cases test the
plugins. Of the eight failures two came from the measuring probe and three are
repaired. The remaining three, in `test_de45c_receipt.py` (P21, P22) and
`test_de45h_reconciliation.py`, compare the hashes of captures that the change
to Pi 1.12.0 took again; they fail on the reference too.

After that run two more waits went away: the store lock tests (11 s to 0.6 s
each) and `test_a_migrated_store_without_a_durable_context_refuses_with_its_reason`,
which waited 10 s for a reader that could not end.

| Selected runs | Before | After |
| --- | ---: | ---: |
| Ten files that interrupt children, SIGINT ignored (202 cases) | 376 s, 12 failed | 71 s, all passed |
| `test_durable_codemode_replay.py`, summed test time in the full runs | 258 s | 110 s |

The changed files (1,831 cases) passed five times in a row in 192 to 226 s, the
last time beside 18 busy loops on the 18 CPUs (load average 77).

### Remaining costs

- Most of the remaining CPU of the ordinary and compaction tests is product
  code: copying and checking JSON trees (`native/agent/json_values.py`) and
  decoding stored rows (`sqlite._decode`).
- `test_session_guard_comparison.py[registration]` waits 26 s: 26 scenarios
  each show for one second that a broken registration makes no progress.
- Under extreme starvation (background priority at load 38, about twenty times
  slower) limits of 15 to 30 s that only end a hang can still run out.

## Delta key resolution

`delta_ops._key` scanned every key of an object and encoded it as UTF-16 on
each miss of the exact Python spelling, so a batch that adds n keys did
O(n²) encodes. The six `test_operation_limit_root_replacement_remains_delta`
4096-operation cases (sync and async on memory, SQLite and reopen) spent
about 24 worker-seconds there. A per-batch index of each object's non-ASCII
keys by UTF-16 units now answers a miss; ASCII keys never need one, because
ASCII code units only arise from ASCII characters. `s` insertion and `d`
removal keep the index current. Results, key spellings and stored bytes are
unchanged; a randomized comparison against the former scan pins that.

| Measurement (atlas, `-n 2`) | Before | After |
| --- | ---: | ---: |
| Six 4096-op session delta cases, summed call time | 25.9 s | 1.4 s |
| `apply_operations`, 4096 new keys | 0.89 s | 0.005 s |
| `apply_operations`, 8192 new keys | 3.93 s | 0.010 s |
