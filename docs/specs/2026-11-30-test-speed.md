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

## Baseline profile

The first run took 557.51 s wall for 21,634 collected items across 680 test
files. Pytest reported 21,420 passed, 188 skipped, 26 failed and 685 teardown
errors. The sandbox denies process inspection during module teardown and both
docs preview refreshes time out.

| Slowest files (under `tests/`) | Worker seconds | What runs |
| --- | ---: | --- |
| `durable/test_tool_interrupted_sdk.py` | 142.2 | Real child processes for crash cuts and cold SDK reopen |
| `test_docs_build.py` | 127.7 | Two live preview refresh deadlines |
| `durable/test_session_guard_comparison.py` | 126.9 | Paired recipes, including bounded non-progress of a broken registration |
| `durable/test_session_checkpoints_comparison.py` | 95.9 | Three-backend module fixture, mutation matrix and real CLI comparison |
| `durable/test_session_commit_comparison.py` | 93.6 | Real native positive and negative controls |
| `durable/test_session_deltas.py` | 75.3 | Parametrized mutations across Memory, SQLite and reopen |

| Slowest cases | Worker seconds | Dominant phase |
| --- | ---: | --- |
| `test_native_negative_controls_through_actual_paired_recipes[registration]` | 77.2 | Call, negative control |
| `test_preview_mirrors_changes_reloads_config_and_cleans_up_child[2]` | 61.3 | Call, preview timeout |
| Same test, signal 15 | 61.3 | Call, preview timeout |
| `test_valid_native_mismatch_still_runs_real_mutant_controls_and_exits1` | 30.7 | Call, multiple actual processes |
| `test_actual_sdk_crash_cold_cli_interrupted_next_answer_and_reopen` | 23.1 | Module fixture setup, interrupted SDK and CLI |
| `test_actual_native_three_backends_match_pinned_session_with_closed_differences` | 21.8 | 19.4 s in three-backend fixture setup |

The terminal PTY module took 34.3 worker seconds over all its cases.
Its slowest case took 4.1 s to drive a real terminal through long-input
wrapping, paste and cursor insertion. A fresh process importing only
`pipy_harness.native.durable.storage` initialized the interactive coding
session via `pipy_harness.runner`, the adapter package and its native adapter.
It also initialized providers through the native package's public re-exports.
