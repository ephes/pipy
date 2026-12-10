# DE35 — Python codemode deterministic start and journal

Target: Pi durable `v1.5.0` (`f9a26365568127461c47a07a37dcb42c140a3ac5`).
Two packages: `packages/codemode` (pi-codemode) for the deterministic
run of the sandbox, code `src/runtime/execution.ts`
(`CodemodeSandboxBase.start()`, `deliver`), `src/runtime/vm.ts`
(`deterministicWasi`, the virtual clock, `prng`, the `started`/`idle`
messages, `during`), `src/runtime/protocol.ts` and the run types of
`src/types.ts` (`CodemodeRunOptions`, `CodemodeRun`, `CodemodeHostCall`,
`CodemodeOutcome`, `CodemodeDuring`), tests `test/deterministic.test.ts`;
and `packages/durable` for the durable tool, code
`src/codemode/codemode.ts` (`CODEMODE_MODULE_VERSION`, `Start`,
`CodemodeRunDoc`, `CodemodeJournalDoc`, `CodemodeCall`: `execute`,
`checkFingerprint`, `onCall`, `onIdle`, `release`, `launchCovered`,
`launch`, `pump`, `decide`), tests `test/codemode.test.ts`.
Plan row
[DE35 / DE34](2026-10-19-durable-execution-plan.md#milestone-c-full-workflows-python-codemode-and-host-facilities),
parity rows P36 (deterministic start, journal, issue acknowledgement,
new-effect gate) and the start half of P37 (refusal before new effects).
P36 and P37 stay OPEN until DE36 closes the replay; P38 and P39 belong
to DE37 and DE38. Docs: [Python codemode](../codemode.md) and, from
DE35b on, [durable tools](../durable-tools.md).

Paths below are relative to `src/pipy_harness/native/`.

## What Pi's durable code mode is

1. **A deterministic run.** `CodemodeSandboxBase.start(code, options)`
   runs a script so that the same start (`startedAt`, `seed`, tools,
   globals, store) and the same results in the same order make the same
   calls with the same arguments and the same output on any VM with the
   same fingerprint. The VM runs in UTC; every WASI clock reads virtual
   time (`startedAt`, then the `now` of the result being processed,
   never backwards; monotonic clocks count from `startedAt`); `random_get`
   draws from a PRNG over the seed; `WeakRef` and `FinalizationRegistry`
   do not exist. The VM reports `started` with its fingerprint (engine
   versions, prelude hash, deterministic version, stack, heap, budget)
   before the script runs, every call as `onCall({id, target: "tool" |
   "global", name, args})` with ids 1, 2, … over tools and globals,
   `onIdle(seq, issued)` whenever it processed result `seq` (0: the
   first run) and waits, and in its result `during: {seq, issued}`.
   `deliver(seq, now, id, outcome)` answers a call as result number
   `seq`; the VM applies results strictly in `seq` order whatever order
   they arrive in, and throws for a call that is not waiting, a `seq`
   used before, a `now` that is not finite.
2. **The start is pinned.** The durable `codemode` tool (`callers:
   ["model"]`, `replay: "safe"`) writes `pi.codemode.run` (task scope)
   once, in its first commit: `version` (`CODEMODE_MODULE_VERSION`),
   `startedAt`, `seed`, `deadline` (`startedAt + timeout_ms`), the
   tools with `jsName`, sample, `structured`, `hidden`, the namespaces,
   the globals, `maxOutputTokens` and the store's values. A rerun starts
   the VM from exactly this record. The VM's fingerprint is recorded
   before any call is admitted; nothing is delivered or launched before
   it is checked or recorded.
3. **The journal is written before delivery.** `pi.codemode.journal`
   (task scope) holds one entry per delivered result, in delivery order:
   the call id, the clock value `at`, `issuedAfter` (the calls the VM had
   issued after processing it, once acknowledged) and, for a global, its
   name, arguments and outcome (a tool's result is its nested call's,
   keyed `c<id>`). `firstIssued` is the count after the first run.
   Finished calls and acknowledged counts go into one commit, one commit
   in flight at a time; a result is delivered only after its commit.
4. **The new-effect gate.** A call is launched only once the issued count
   of the drain that made it is committed. So every key an earlier
   attempt admitted is at most its last recorded count, and a replay that
   checked every recorded count has made every call an earlier attempt
   could have admitted.
5. **Refusals before the VM.** A stored outcome is returned without a VM;
   another module version, a passed deadline or (once the VM started)
   another fingerprint ends the call with an error result, stored once.
   Replay, divergence and the release barrier (`deliverReplayed`,
   `release`, `earlier`, `diverge`) are DE36's.

## What main already has

- **Ordinary Python codemode (CM1).** `codemode/host.py` runs one
  script in a fresh worker (`codemode/worker.py`, the only module that
  imports `wasmtime`) that runs CPython 3.14.7 on WASI with
  `codemode/prelude.py` as `-c`; JSON lines on the guest's stdin and
  stdout carry `call`, `discover`, `result`, `text`, `image` and `done`;
  replies go back in the order calls settle (`.submit()` gives Pi's
  `Promise.all`). The worker reports `ready` (backend, wasmtime version,
  runtime sha256) and `exit` on a private status fd, exits when its host
  dies (`EXIT_ORPHANED`) and has an epoch CPU backstop. The guest has an
  empty environment, a fixed argv, read-only `/lib` and the real WASI
  clocks and randomness. Codemode is opt-in (`+codemode`) and pipy runs
  without `wasmtime`.
- **Ordinary loop pieces.** `coding/codemode_runner.py` (the session's
  tool), `coding/codemode_store.py` and `repl/codemode_session_store.py`
  (the `codemode-store` custom entries), `codemode/source.py` (Pi's
  options line), `codemode/result.py` (Pi's result layout).
- **Durable discovery (DE34a, DE34c in progress).** `durable/search.py`;
  DE34c adds the start record of tools and namespaces and `discover()`.
- Not on main: a deterministic run, a durable codemode tool, its run and
  journal documents, replay (DE36), the durable store and output files
  (DE37), model operations (DE38).

## Slices

| Slice | Scope | Depends on | Status |
| --- | --- | --- | --- |
| DE35a | Deterministic run mode of the Python sandbox, no Storage: `codemode/deterministic.py` `start_script(code, *, started_at, seed, tools, store, limits, on_started, on_call, on_idle, cancel, …) -> ScriptRun` (`deliver(seq, now, call_id, outcome)`, `finished`, `outcome` future); the worker shadows WASI `clock_time_get` and `random_get` (decisions 1–4) and reports the fingerprint (decision 7); the prelude in deterministic mode reads framed replies (decision 5), numbers results, reports `idle` before every blocking read and `during` in `done`; discovery helpers are the run's globals (decision 6). Pi `deterministic.test.ts` ported; determinism probes; a SIGKILLed host's run replayed in a fresh process gives the same issue trace. | main | Implemented |
| DE35b | The durable `codemode` tool's first attempt: `durable/codemode_tool.py` (registration: `codemode`, implementation `pi.codemode.codemode`, `callers=("model",)`, `replay="safe"`, the `code` schema and options line), `durable/codemode_docs.py` (`pi.codemode.run`, `pi.codemode.journal`, task scope, retired with the task), `durable/codemode_journal.py` (the pump: one commit in flight, results and acknowledged counts in one commit, delivery after commit, the launch gate of item 4); the start pin from DE34c's record and the call's clock; fingerprint recorded before any admission; nested calls through the call's `DurableNestedCalls.execute(name, arguments, key=f"c{id}")` (`durable/tool_nested.py`); a decided outcome stored once and returned on rerun without a worker; version and deadline refusals. Interim (until DE36): a rerun that finds a start without an outcome ends with a stored error result and admits nothing. Memory and SQLite; SIGKILL cuts before the first admission, after a journal commit before delivery, after delivery before the next count commit; the stored journal is the exact issue trace. | DE35a, DE34c | Implemented |
| DE35c | Evidence and docs: the DE35a probes and DE35b traces under every supported host Python (3.11–3.15) and the pinned guest, a native trace fixture (`codemode-journal-v1`) with the declared differences to Pi (Python, not JavaScript; decision 8), the durable codemode recovery section of [durable tools](../durable-tools.md); P36 stays OPEN for DE36. | DE35b | Implemented |

Order: a, then b (after DE34c lands), then c. Each slice is sized for
about one worker run. DE35b depends on DE34c only for the tool and
namespace record of the start; if DE34c has not landed, DE35b records
`tools` and `namespaces` from `resolve_agent` with the same field names
and DE34c replaces the builder.

### How DE36–DE38 follow on DE35

| Milestone | Builds on | Slices (outline) |
| --- | --- | --- |
| DE36 | DE35b's journal and gate | a: replay delivery in journal order (`deliverReplayed`), recorded globals answered from the journal, nested calls reattached by key, the catch-up barrier (`onIdle` of a rerun: recorded counts must match, a missing one recorded); b: `release()` checks every held call against an earlier attempt's key (`earlier`) before any launch, the rerun without journal entries (release at the first acknowledgement), replaces DE35b's interim refusal; c: divergence (another call, order, name, arguments, count, global; ends too early; waits without a recorded call) as a stored error and an abort the script cannot catch, owned nested calls aborted by cleanup; the fingerprint refusal on rerun; restart stress with the real guest; closes P36 and P37. |
| DE37 | DE36 | a: `pi.codemode.store` (conversation scope, rewindable, fork as of the entry); the outcome is committed with the store writes staged, and the writes are applied in the commit of the call's receipt, after `afterTool` (the DE37 spec, decision 3); b: Pi `output.ts` result formatting, `max_output_tokens`, the recorded output directory (created once, files overwritten on rerun), image files, details rows (`calls`), tool result mapping (`outcomeOf`: structured values, error properties); replaces the custom-entry path for durable sessions; P38 with DE34. |
| DE38 | DE37 | a: `models.*` catalog globals and secret stripping; b: internal `pi.codemode.*` tools (classify, generate images) as hidden nested tools, at most four at once, slot waits not launched after the script ends, usage once; c: host installation (MCP `codemode` exposure stops being read as `deferred`), the pinned comparison of the durable tool; P39. |

### Items earlier slices deferred to DE35

| Deferred item | From | Slice |
| --- | --- | --- |
| A durable codemode tool and its run document | DE34 overlaps | DE35b |
| Discovery record stored in the run document | DE34c | DE35b (start pin) |
| MCP `codemode` exposure read as `deferred` | DE24e2a, DE34d | Stays; DE38c |
| "Fail before effect on unsupported nondeterminism" | plan row | DE35a (fingerprint, declared limits), DE36 (barrier) |

### Overlaps

| Area | Other work | Who takes what |
| --- | --- | --- |
| Ordinary codemode (`run_script`, the session tool) | CM1, done | Unchanged: deterministic mode is a separate entry point; the prelude and worker keep their ordinary behaviour unless the run request asks for deterministic mode. |
| Codemode discovery | DE34b/DE34c (in progress) | DE35 does not touch `coding/codemode_discovery.py` or `durable/codemode_discovery.py`; DE35b consumes DE34c's record. |
| Nested tool calls, keys, `NestedCallDoc` | DE24, DE31j (in progress) | DE35b calls the existing `DurableNestedCalls.execute(..., key=...)` (`durable/tool_nested.py`, built by `tool_execution.nested_calls`); it does not change nested call recovery. |
| Environment, coding tool output | DE32b5, DE33f (in progress) | Not touched. DE37 writes output files through the environment. |
| Scheduler, session core | — | Not changed (decision 12). |

## Design decisions

Decided here without an owner question; a later slice that changes one
records why.

1. **Determinism at the WASI boundary.** CPython's clocks and randomness
   reach the guest through WASI `clock_time_get` and `random_get` from C
   code (`datetime.now()`, `time.time()`, the hash secret, `random`'s
   seed, `os.urandom`), so patching Python names in the prelude cannot
   cover them. In deterministic mode the worker defines both imports
   itself (`Linker.allow_shadowing`) over the WASI ones; everything else
   stays wasmtime's WASI. The guest cannot reach the host functions any
   other way.
2. **The virtual clock.** `CLOCK_REALTIME` reads `now` in nanoseconds;
   every other clock id (monotonic, process and thread CPU time) reads
   `now - started_at`. `now` starts at `started_at` (also while the
   interpreter starts: CPython seeds nothing from the clock, unlike
   QuickJS, so Pi's seed-derived start-up clock is not needed) and moves
   only when a result is delivered, to `max(now, at)`. `clock_res_get` is
   not shadowed. `time.sleep` still sleeps in real time without moving
   the clock. The guest's time zone is UTC: WASI has no zone data and the
   environment is empty.
3. **Randomness from the seed.** `random_get` fills its buffer from a
   stream of SHA-256 blocks: block `i` is
   `sha256(b"pipy-codemode-random\0" + seed.to_bytes(4, "little") +
   i.to_bytes(8, "little"))`, consumed in order across calls. It is
   available in every supported host Python's `hashlib` and its values
   do not depend on the host. Because CPython takes its hash secret from
   `random_get` and the environment is empty (no `PYTHONHASHSEED`), `str`
   hashing and set iteration follow the seed. The seed is a 32-bit
   unsigned integer, as Pi's.
4. **The clock reaches the worker on its own pipe.** The worker does not
   see the guest's stdio. The host passes it a clock pipe (its read end
   by number in the run request); before the host writes reply `k` it
   writes `at_k` to that pipe, and the worker's `clock_time_get` drains
   the pipe without blocking before it answers. The host writes reply
   `k + 1` only after the guest's `idle(k)`, so the guest reads the
   clock of result `k` from the moment it reads reply `k` until it has
   processed it. Between sending `idle(k)` and receiving the first byte
   of reply `k + 1` the clock may already read `at_{k+1}`, so nothing in
   that window may read it: the prelude disables the cyclic garbage
   collector from before it sends `idle(k)` until it has read the reply
   (and restores the script's setting), so no finalizer, weakref callback
   or `gc.callbacks` entry runs there, and the prelude drops no reference
   to a script object in it. A DE35a probe reads the clock from
   finalizers of cyclic garbage across many results.
5. **Replies are framed.** How a pipe splits a line between reads would
   change the guest's allocations and so `id()` values and the iteration
   order of sets of objects. In deterministic mode a reply is
   `<byte length>\n<JSON>`; the prelude reads the header byte by byte and
   the body into one buffer of that size with `readinto`, so its memory
   does not depend on the chunking. The host keeps at most one reply in
   flight (decision 4).
6. **Globals are the discovery helpers, keyword arguments kept.** Pi's
   globals are spread argument lists; pipy's `search_tools`,
   `describe_tool` and `describe_namespace` send their arguments by
   parameter name. In deterministic mode a `discover` line is a host call
   with `target="global"`, its `args` the dict the guest sent; ids
   continue the tool calls' sequence as in Pi. DE38 adds the `models`
   globals.
7. **The fingerprint.** The worker composes it in deterministic mode and
   sends it in its `ready` line: `cpython-wasi <runtime sha256>, wasmtime
   <version>, prelude <sha256 of prelude.py, 16 hex>, deterministic
   <DETERMINISTIC_VERSION>, memory <bytes>`. The host calls
   `on_started(fingerprint)` before it hands on any call. The host
   Python's version is not part of it: it runs only the worker, and the
   guest is pinned. The CPU backstop is not either: it ends a run, it does
   not change one.
8. **Declared limits of determinism.** File metadata and directory order
   under `/lib` come from the host's copy of the pinned runtime and may
   differ between installations; real sleeping; a script that depends on
   them is unsupported. Where they change what a rerun checks (its calls
   and arguments, the counts, where it ends, the calls an earlier attempt
   admitted), DE36's barrier ends the rerun before any new effect;
   otherwise the rerun goes on and its output may differ (qualified in
   DE36d). These, Python instead of JavaScript (no `WeakRef` removal:
   CPython's `weakref` and `gc` are deterministic for the same
   allocations), and keyword-argument globals are DE35c's declared
   differences.
9. **The run API is threaded, the durable tool async.** `start_script`
   returns at once. Its callbacks run on one dispatcher thread, in the
   order of the guest's lines, and must not block; `deliver` and
   `cancel` may be called from any thread; `ScriptRun.outcome` is a
   `concurrent.futures.Future`, which the durable tool awaits with
   `asyncio.wrap_future` and feeds callbacks into its loop with
   `call_soon_threadsafe`. `deliver` raises at once (`ValueError`) for a
   call that is not waiting, a `seq` below 1 or used before, a `now` that
   is not finite, or an outcome that is not JSON.
10. **Outcomes.** `{"ok": true, "value": <JSON>}` returns the value to
    the script; `{"ok": false, "message": str}` raises `ToolError` (a
    tool) or `ValueError` (a global) with the message. Pi's rejection
    `properties` (a tool's `structuredOutput` on the error) are DE37's,
    with the rest of the tool result mapping.
11. **Abort and end.** Cancelling a deterministic run ends it as
    `aborted`, which the script cannot catch, as the ordinary run. Once a
    run is `finished`, `deliver` is a no-op (Pi drops a late result).
12. **No pin raised; own modules.** `durable/scheduler.py` and
    `durable/session_core.py` are not changed by DE35. The host side of
    deterministic mode is `codemode/deterministic.py`; `host.py` gains
    only the seams it needs. DE35b's durable modules are new files added
    to the closures of the pinned comparison manifests.
13. **Module version.** The durable start records
    `CODEMODE_MODULE_VERSION = 1`, pipy's own counter (Pi's is 2): it
    versions pipy's result mapping, globals and start data, not Pi's.

## DE35a acceptance

`tests/test_native_codemode_deterministic.py` against the real runtime
(skipped without `wasmtime` or the installed runtime, as the other
runtime tests), plus pure tests of the PRNG and the clock in the worker
module. No Storage, so no Memory, SQLite or reopen cases.

- **Pi's `deterministic.test.ts`, in Python.** Same start, seed and
  results give the same calls, idles and output; `time.time()` reads
  `started_at`, then the delivered `at`; `time.monotonic()` counts from
  0; the seed, not the start time, decides `random.random()`; seed 0 has
  its own values; UTC whatever the host's `TZ`; results apply in `seq`
  order whatever order they are delivered in (idles `[(0, 2), (1, 2)]`);
  the fingerprint comes before any call, idles report the issued counts
  (`[(0, 1), (1, 3), (2, 3)]`); a memory limit changes the fingerprint;
  discovery globals are numbered with the tools and errors raise; the
  clock never goes backwards and a non-finite `now` raises; `during` for
  a returned, a failed and a first-run script; `deliver` raises for a
  call that is not waiting and a `seq` used twice; cancelling ends the
  run as `aborted` past a `try`; `finished` once it has its outcome.
- **Determinism probes.** One script prints clocks (`time.time`,
  `time.time_ns`, `monotonic`, `perf_counter`, `process_time`,
  `datetime.now()`, `datetime.now(timezone.utc)`), randomness
  (`random.random`, `os.urandom`, `uuid.uuid4`, `secrets.token_hex`,
  `hash("x")`), iteration (a set of strings, a set of `object()`s by
  `id`, `dict` of `id`s), imports (`sys.modules` keys after importing
  `json`, `decimal`, `collections`) and the input globals (`ALL_TOOLS`,
  `load()`, `dir(tools)`); two runs give identical output, a pinned
  first value for seed 1 (a change must change the fingerprint), and a
  run whose replies the host writes one byte at a time gives the same
  output as one written at once (decision 5).
- **A killed host replays.** A host process runs a script that makes
  three calls with interleaved `.submit()`, records each delivery and
  idle to a file, and is SIGKILLed after its second delivery (blocked
  after the kill: the hook waits on an event that never comes, as
  `tests/durable/test_initial_submission_identity.py`). Its worker exits
  (`EXIT_ORPHANED`). A fresh run in the test process with the same start,
  delivering the recorded results in the recorded order, reports exactly
  the recorded calls (ids, names, arguments) and idles, then continues
  live to the same outcome as an uninterrupted run.
- **Defaults unchanged.** The ordinary `run_script` keeps its protocol,
  reply order and real clocks (a test pins that `time.time()` in an
  ordinary run is the host's time and two ordinary runs' `random` values
  differ); importing `codemode.deterministic` imports no `wasmtime`.

Without the change the test file fails at import (no
`codemode.deterministic`).

### DE35a decisions (2026-12-08)

14. **Callbacks may run before `start_script` returns.** Pi's callbacks
    run on the event loop after `start()` returned. Here they run on the
    run's dispatcher thread as soon as the guest reports; a threaded
    caller that needs the run object in a callback gates on
    `on_started` (the tests do), and DE35b's asyncio tool schedules every
    callback on its loop, which runs only after the coroutine stored the
    run.
15. **Unknown names on the wire are violations.** The ordinary host
    answers a `call` line naming a tool the run does not have with an
    error reply. A deterministic run cannot: an answer outside the
    numbered results would break their order. The prelude never sends
    such a line (it raises in the script), so a line that does is a
    sandbox error, as are an `idle` line in any other form than the
    prelude's (`{"type":"idle",...`), out of order or with the wrong
    count, and a `done` line without its position.
16. **Answers.** An answer that is not JSON raises `ValueError` from
    `deliver` and the call keeps waiting (Pi). An answer over the 16 MiB
    reply limit becomes an error answer with the ordinary host's text;
    it depends only on the answer, so a replay gets the same. Clock values
    are whole milliseconds, halves rounded up as Pi's `Math.round` does
    (`math.floor(value + 0.5)`, not Python's half-to-even `round`).
17. **Pinned values.** Seed 1's first `random.random()` after the
    interpreter starts is `0.9969009425605475`; seed 0 gives
    `[0.8824621153382276, 0.14123031833737765]`. A change to the worker's
    stream or the runtime that changes them must bump
    `DETERMINISTIC_VERSION` or the runtime pin, which the fingerprint
    carries.
18. **A failing callback** ends the run as a sandbox error, as a failing
    tool callback of the ordinary host does.
19. **The finalizer window is pinned by a unit test.** The window of
    decision 4 is microseconds wide, so the runtime probe (cyclic garbage
    whose finalizers read the clock across 40 results, delivered at
    random real times) passes with or without the fix. A host-side test
    of the prelude's `Wire` pins that the `idle` line is sent and the
    reply read with the collector off, and that a script's own
    `gc.disable()` is kept.
20. **Host functions check guest ranges first.** wasmtime-py passes i32
    parameters signed; the shadowed functions read addresses and lengths
    unsigned and refuse (`EFAULT`) a range outside guest memory before
    generating anything, and `random_get` generates and writes in 64 KiB
    pieces, in time linear in its length and bounded host memory (DE35a
    review rounds 1 and 2).

DE35a review (Claude Opus, high): round 1 one Warning (quadratic
`random_get`, guest-sized lengths) and two Suggestions (signed i32
parameters, half-up rounding), fixed; round 2 one Warning (host memory
for a guest-sized `random_get`), fixed; round 3 CLEAN.

## DE35b acceptance

`tests/durable/test_durable_codemode_tool.py`, against the real runtime
(skipped without `wasmtime` or the installed runtime), Memory and SQLite:

- The registration (Pi `createCodemodeTool`): model-only, replay-safe,
  the open `code` schema, the options line in the description, the
  `codemode` section; nothing installs it; importing the modules imports
  no `wasmtime`. An invalid options line is an error before any commit.
- A first attempt: the start pinned once (version, `startedAt`, seed, the
  DE34c record's tools and namespaces, globals, `maxOutputTokens`,
  `deadline` from `timeout_ms`, `store`), the fingerprint recorded before
  the first launch, every launch covered by a committed count, each tool
  call a nested call keyed `c<id>`, each result delivered after the commit
  that journaled it, and the journal equal to the run's issue trace (ids
  in delivery order, `firstIssued` and every `issuedAfter` equal to the
  idles, a global's name, arguments and outcome). A failing call raises
  `ToolError`, a failing discovery call `ValueError`, a failing script is
  a stored error. The outcome is stored once; a reopened SQLite session
  keeps the result and runs nothing again, and the documents retired with
  the task.
- SIGKILL cuts (the hook blocks after the kill): after the fingerprint's
  commit before any admission, after the first result's journal commit
  before its delivery, after that delivery before the next count commit,
  and after the outcome's commit. The rerun of the first three returns
  the stored interim error without a worker and admits nothing new; the
  last returns the stored outcome without a worker. A rerun under another
  module version or after the deadline ends with its stored refusal.

Without the change the test file fails at import (no
`durable.codemode_journal`).

### DE35b decisions (2026-12-08)

21. **The attempt runs on a private loop on the tool's thread.** A durable
    tool runs on a worker thread with a blocking task API (DE31d), so
    `DurableCodemodeTool.invoke` runs the attempt (`CodemodeCall`,
    `durable/codemode_journal.py`) with `asyncio.run`: the run's
    callbacks reach that loop with `call_soon_threadsafe`, `api.commit`
    and `nested_tools.execute` run in threads, and the attempt's state is
    touched only by the loop (decision 9 in practice). When the script
    ends, a per-call stop event ends every wait for a nested call and
    keeps calls not admitted yet from being admitted; the attempt waits
    for its own commits before it decides.
22. **Order of the refusals.** The first commit returns a stored outcome
    (no worker); else it pins the start if none is there. Then: another
    module version, a passed deadline (measured against the call's clock
    when the rerun starts), and, until DE36, any other rerun (a start
    without an outcome) each end the call with a stored error result and
    start no worker. The interim text is "The script was interrupted by a
    restart and cannot resume: resuming a script is not supported yet.
    Run it again." Nested calls an earlier attempt admitted are not
    touched by the attempt; a live one is ended by the call's settlement
    (`end_nested`, DE24c), as Pi's cleanup does.
23. **What is stored, and what waits for DE37.** The decided outcome is
    `{"output": [{"type": "text", "text": ...}], "isError": ...}` in
    `pi.codemode.run`'s `result`, the text being the ordinary result
    layout (`codemode/result.py`) within the start's `maxOutputTokens`.
    `details` (call rows), images and output files, Pi's `output.ts`
    formatting and the durable store are DE37's: the start's `store` is
    `{}` and a durable script's `store()` writes are not kept yet.
24. **Nested results, DE35b's part of `outcomeOf`.** A tool whose start
    entry is `structured` returns its structured value, also on an error
    result that carries one, and `None` when a successful result has none;
    any other tool returns its text; any other error raises `ToolError`
    with the tool's error text (`tool_error_text`). Error properties and
    image blocks are DE37's.
25. **Globals and their journal entries.** `start.globals` lists
    `{"name"}` per discovery helper (no `spread`: decision 6 keeps keyword
    arguments). A global's entry stores the arguments as the guest sent
    them, which are all of the helper's parameters with their defaults
    (`search_tools` sends `query`, `limit`, `namespace`), and its outcome
    as `{"ok": true, "value"}` or `{"ok": false, "message"}`; the answers
    come from the start record alone (DE34c).
26. **Clock and seed.** `startedAt` and every entry's `at` are the host's
    wall clock in whole milliseconds (`_now`), the seed is 32 random bits
    (`secrets`). A script that never waits (no call) journals nothing; a
    script's last result has no `issuedAfter` when the script ended after
    processing it.
27. **The registration.** `codemode`, implementation
    `pi.codemode.codemode`, revision the digest of its declaration, the
    open schema `{"code": "Raw Python source."}` held as a foreign schema
    (as `tool_search`), and, until DE38 ports Pi's `codemodeDescription`,
    the ordinary tool's description (which documents the options line).
    The sandbox gets the start's tools that are not hidden, the first of
    two that share a script name. The `codemode` extension adds the
    `codemode` section (DE34c); nothing installs it (DE38c).
28. **A stopped call decides nothing.** When the tool call's cancel event
    is set while the script runs, the run is cancelled, nothing is stored
    and the attempt raises, so the call ends as an interrupted tool and a
    later attempt is a rerun. A failed commit or delivery ends the attempt
    the same way.
29. **Arguments that are not durable JSON fail only the script's call.**
    A tool call whose arguments `DurableNestedCalls.execute` would refuse
    before any admission (not an object of strict durable JSON, such as an
    integer beyond 2^53) is checked by the attempt itself and answers the
    script with an error (`ToolError`) without calling `execute`; a
    refusal `execute` raises (a key admitted with another tool or other
    arguments, DE36's divergence) ends the call. A a global whose arguments cannot be journaled answers
    with an error (`ValueError`) and its journal entry leaves `args` out;
    both depend only on the arguments, so a replay gets the same answer
    (DE36 compares a missing `args` with arguments that fail the same
    check). Every blocking wait of the attempt (a commit, a nested call)
    runs on a thread of its own, so any number of a script's calls are
    admitted at once and the journal never waits behind them (DE35b review
    round 1).

DE35b review (Claude Opus, high): round 1 one Warning (a refused nested
call or an unjournalable global ended the whole call) and one Suggestion
(nested-call waits shared a bounded pool with the journal's commits),
both fixed (decision 29); round 2 converged with one Suggestion (a
catch of every `NestedCallRefused` would also turn DE36's key mismatch
into a catchable error), taken: the attempt checks the arguments itself.

## DE35c acceptance

`tests/durable/test_codemode_journal_fixture.py` against the real runtime
(skipped without `wasmtime` or the installed runtime) and the fixture
`tests/fixtures/durable/codemode-journal-v1.expected.json` with its
manifest `codemode-journal-v1.manifest.json`:

- **The probes.** The DE35a determinism probes (clocks, randomness,
  hashing, set and `id` iteration, imports, the input globals, then four
  calls with `.submit()` and a discovery global) of one deterministic run,
  started at Pi's `STARTED_AT` with seed 1 and answered in call order, with
  their calls, idles, `during` and fingerprint, equal to the fixture.
- **The traces.** Six first attempts of the durable tool on Memory and on
  SQLite, both equal to one fixture value each: `sequential`, `globals`
  (three discovery helpers, one failing, numbered with a tool call),
  `clock-and-randomness`, `failing`, `no-calls` (an options line, nothing
  journaled) and `refused-arguments`. Each pins the start with its
  fingerprint, the calls, idles, launches and deliveries, the stored
  journal, the nested-call keys, the tool runs and the stored outcome.
- **The cuts.** The four DE35b SIGKILL cuts on SQLite (the hook blocks
  after the kill): the stored run and journal, the nested keys and runs at
  the cut, and the stored result of the rerun with the nested keys and runs
  after it.
- **The manifest.** Pi's sources at the pin (checked against a Pi checkout
  when `PIPY_PI_SOURCE` names one), the native closure by content (a
  changed closure file fails until the fixture is rerun and the manifests
  rehashed) and the 13 declared differences to Pi, each with its Pi
  source, Pi's behaviour, pipy's and its owner.
- **Every host Python.** The DE35a, DE35b and DE35c test files pass
  unchanged under CPython 3.11.15, 3.12.15, 3.13.12, 3.14.10 and 3.15.2
  (`uv run --python 3.1x`, one at a time, each in its own environment;
  wasmtime 49.0.0, runtime CPython 3.14.7 WASI `2e064d3f…`): 61 passed and
  the Pi-source check skipped in each (2026-12-09). The fixture is the
  same values under each, so the guest's trace does not depend on the host
  Python.

Without the change the test file fails: the fixture and its manifest do
not exist.

### DE35c decisions (2026-12-09)

30. **A native fixture, pinned like a comparison.** Pi's durable code mode
    runs JavaScript, so no Pi capture can equal a Python script's trace;
    DE38c's pinned comparison of the durable tool compares what can be
    compared. Until then the fixture is native, and its manifest carries
    what a comparison manifest carries (`reference_commit`, `sources`,
    `closure`) plus `declared_differences`. The fixture's values are made
    repeatable through the attempt's seams only: the call's clock
    (`codemode_journal._now`) is a counter, `startedAt` and then one second
    per reading, and the seed is fixed. The fingerprint keeps the wasmtime
    version to its major version (the lock pins 49.0.0, the extra allows
    any 49.x), and the result layout's wall time, the host's real time, is
    masked; nothing else is.
31. **The fixture is rewritten, not edited.** A test run with
    `PIPY_CODEMODE_JOURNAL_FIXTURE=write` (serially) writes each value;
    a second run without it checks both backends against the one value.
    The manifests are then rehashed.
32. **Nested calls run in turn.** Native tool tasks run one at a time
    until after DE26 (DE25e), so the nested calls of one script never
    overlap and a later call's result cannot arrive before an earlier
    one's; which of two calls a script submits together runs first depends
    on which is admitted first. Pi's "replays results in the order they
    arrived" scenario therefore has no native fixture value; it is the
    declared difference `nested-calls-in-turn`, and the journal records
    delivery order whatever it is. DE36's replay must deliver in journal
    order, not in call order.
33. **The host-Python matrix is evidence of the slice, not a gate.** The
    worker runs the three test files once per supported host Python and
    records the versions and counts here; the ordinary suite runs under the
    project's Python. A change to the closure reruns the fixture under one
    Python; a change to the worker, prelude or runtime pin reruns the
    matrix.

DE35c review (Claude Opus, high): round 1 CLEAN, no findings.
