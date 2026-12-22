# Durable code: refactoring plan (2026-12-22)

Goal: the durable execution code is easier to understand, change and test.
Behaviour, public interfaces, stored formats and CLI commands stay as they are.
Each step lands on its own, tested and reviewed, so the work can stop after any
of them. This plan adds no features and no speculative abstractions.

## What the code looks like today

Measured on `7dcf6a655` over 60 days of history.

- `durable_product_api.py` (4,466 lines, 158 changes) holds one class of about
  3,100 lines. It opens and creates stores, admits input, drives runs and
  compactions, rebinds models and tool catalogs, takes operator decisions and
  forks, over some forty private fields. It is the only durable module without
  a size gate: the 2,452-line ceiling covers `native/` only.
- Four ordinary routes change together (15 to 19 shared commits per pair):
  `rpc_durable.py`, `tui_durable.py`, `headless_durable.py` and
  `product_durable.py`. RPC and TUI hold two copies of "open the selected
  store", and three routes import private startup helpers from the print route.
- `native/durable/` repeats a few protocols by hand: how a run starts (six
  writers), how a failed run ends (five), how an observer callback is delivered
  (three) and how a generation waits for its compaction (two).
- `durable_rpc.py` mixes four concerns in one server class; three copies of
  the side-thread bookkeeping differ, and the difference is a race.
- Nearly every commit re-pins about nineteen fixture manifests (1,053 of 1,370
  commits), each time with a throwaway script.

## Rules for every step

1. Pin today's behaviour first where no test covers the code that moves.
2. A step is worth it when one responsibility ends up in one place, or a copy
   or dead code is gone. Cutting a file is not a goal.
3. No forwarding aliases for moved private names: callers and tests follow.
4. Bugs found on the way are separate commits with a test that fails before.
5. Manifests change only through `just durable-repin`. Measured values,
   receipts and upstream references never change.

## Steps, most valuable first

| Step | Content | Why here |
| --- | --- | --- |
| 0 | `just durable-repin`; the defects found while reading | Every later step needs the re-pin; fixes should not wait for the rest |
| 1 | One module owns what all ordinary routes share at startup: settings and trust, profile, start, opening the selected store | Removes the copies behind the most frequent joint changes |
| 2 | `durable_product_api.py`: the store binding (create, open, catalog checks) and the configuration (model, settings, catalog, start) each get one owner beside the session | The most changed file; these two parts have the clearest own state |
| 3 | `native/durable/`: one implementation each for starting a run, failed-run endings, observer delivery and the compaction wait; dead code out | Small copies of delicate protocols; it makes step 4 readable |
| 4 | `generation.py` and `tool_execution.py`: streamed partials and abort settlement move out; they own their state or have none | The next two most changed runtime files |
| 5 | `durable_rpc.py`: the side threads out of the server | Independent of the runtime steps |

## Left alone on purpose

- The scheduler's core (`_guard`, `_index`, reservation, drains): every part
  reads the same fields under one lock, so a cut would only spread the
  invariants over files.
- The RPC server's run and compaction driver: its ordering came out of many
  review rounds and it exists once.
- The RPC server's committed reads: they exist once and read the server's
  own state, so moving them would only cut the file.
- `session_core.py`'s paired synchronous and asynchronous facades: typed
  one-line methods over one core.
- The manifests' design (hashing most of `src/`): that is the evidence
  contract of the reference comparisons, not a refactoring question.

## Status

Updated with each step.

| Step | State |
| --- | --- |
| 0 | done |
| 1 | done |
| 2 | done: `durable_product_store.py`, `durable_product_configuration.py`; host commits and preflight checks moved out with them |
| 3 | done: `create_generation`, `write_run` and `write_continue` in `submissions.py`, `deliver` and `end_observer` in `document_observers.py`, `wait_compaction` in `generation_compaction.py` |
| 4 | done: `generation_partial.py`, `tool_abort.py` |
| 5 | done: `durable_rpc_threads.py`; the race (a session change right after a `bash` or `/mcp` response refused `busy`) is fixed |

## Why it stops here

Measured after step 5. No two durable modules share a block of statements
longer than eleven lines, and the longer repeats within one module are mostly
the paired synchronous and asynchronous facades. No private function is unused.
`durable_product_api.py` went from 4,552 to 3,012 lines and its class from
3,123 to 2,401. What the class still holds (admissions, the drive of runs and
compactions, forks, operator decisions) works on one control lock and one
current run, so a further cut would spread that state over files instead of
giving it an owner.

Not examined for this plan: the inside of the terminal host
(`durable_tui.py`). It is the next candidate when its code changes.
