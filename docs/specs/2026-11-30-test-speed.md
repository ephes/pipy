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
