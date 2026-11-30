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
