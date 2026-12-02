# DE22 — durable hook composition and first-writer memos

Target: Pi durable `v1.5.0` (`f9a26365568127461c47a07a37dcb42c140a3ac5`),
`packages/durable/src/harness/{scheduler,tool,generation,types}.ts`
(`hooks.each`, `HookApi`, `ToolHooks`, `GenerationHooks`) and bridge rows
U43, U45, U47 and U48. Plan row
[DE22 / DE21](2026-10-19-durable-execution-plan.md#milestone-b-complete-scheduling-queues-policies-and-observation),
parity row P25, which stays OPEN until the pinned comparison closes it.
Replay guide: [Durable hooks](../durable-hooks.md).

Paths below are relative to `src/pipy_harness/native/durable/`.

| Slice | Scope | Status |
| --- | --- | --- |
| DE22a | `hooks.py`: composition in extension order (a throw is reported with its extension, cancel propagates), `HookApi` with first-writer memos and raw `entry`/`entries` reads (U48), per-phase agent resolution, refusal of unadapted hooks. | Implemented |
| DE22b | `tool_hooks.py`, `tool_execution.py`: `beforeTool` (first block wins, a throw blocks, arguments replace) and `afterTool` on every result the tool task writes (U45), run before the receipt commit. | Implemented; `afterTool` on `tool_unavailable` and abort results open (see decisions) |
| DE22c | `generation_hooks.py`: `beforeProviderRequest` on every request attempt (U47). | Implemented |
| DE22d1 | `pi.generation` version 2 and the identity migration of stored version 1 records (`generation_tasks.py`); every reader of stored generations accepts both versions. | Implemented |
| DE22d2 | `generation_run_end.py`: `afterRun` run-end tasks (U43): `finish`/`drain`, owned run-end children keeping the generation (and so its conversation) busy, completion after them. | Implemented for agent-source generations; product runs and terminate rounds open (see below) |

## Coordinator decisions (2026-12-02)

Recorded when DE22a–c were carried onto main (after DE19c and DE21).

- **`afterRun` (U43)** is its own slice, DE22d: generation version 2 with
  `finish`/`drain` and owned run-end child tasks. It was refused as
  unadapted until DE22d2 landed (2026-12-02).
- **Hook source of tool tasks.** A tool task keeps reading its hooks from
  the agent source of the running `pi.generation` definition. A lookup
  bound to the registry comes with DE23.
- **Trust.** Hooks are trusted extension code. A handler that mutates live
  objects with `object.__setattr__` (for example the payload's
  `ClientIdentity`) is out of scope. A `beforeProviderRequest` replacement
  with numbers outside the durable JSON domain is reported and dropped.
  Both round-5 parked findings are thereby closed as documented behaviour
  ([Trust](../durable-hooks.md#trust)).
- **`afterTool` parity gap (open).** Pi runs `afterTool` on every result a
  tool task writes; native skips `tool_unavailable` and abort results. The
  fix is not small: Pi settles an unoffered call in a `pi.tool` version 3
  task (input `unoffered`) and writes `aborted`/`interrupted`/`abandoned`
  results from the tool abort handler through `afterTool`. Native writes
  `tool_unavailable` in the generation's round admission and stores no new
  result on abort. Aligning needs a tool task version bump, abort results,
  a new round shape and changes to the pinned fixtures. It stays open for a
  later slice; P25 stays OPEN. Details:
  [open parity gap](../durable-hooks.md#tool-hooks-de22b).

## DE22d1 acceptance

`tests/durable/test_generation_migration.py`: the current generation is
version 2; a pending version 1 record (written as a version 1 Harness
writes it) migrates and completes under version 2 on Memory and SQLite,
its answer receipt a version 2 frame; on SQLite a version 1 generation
whose tool round a close cut continues under version 2: the tool child
settles while the parent is still version 1, the parent migrates when it
is reserved, reads its version 1 `tools` frame, and history keeps receipts
of both versions, which the completed projection and inspection read;
inspection reports a version 1 generation as `supported`. The historical C2
joins (stores an old SDK wrote with version 1) complete under version 2.
Four of the five cases fail without the change (the fifth, a version 2
store's own reads, is the control).

Review round 1 (two Warnings, fixed with three failing-first cases): a
version 1 record carrying a version 2 frame was read as valid and ran; it is
now refused by every reader and not migrated, so it never runs. Inspection
counted any migration handler of a `pi.generation` definition, while the
scheduler admits only native's own; the support row now records only that
handler, so a host definition's migration reads as
`definition_version_mismatch` there too. Two suggestions (an unused helper,
a duplicate import) were applied.

Native differences: Pi migrates when a record is loaded; native migrates
when the scheduler reserves the record or an abort resolves it, so a
waiting version 1 parent stays version 1 until its round wakes it, and
readers accept both versions meanwhile.

## DE22d2 acceptance and Pi comparison

`tests/durable/test_after_run.py` ports the scenarios of Pi's
`harness-after-run.test.ts` that native can reach, over Memory and SQLite:

| Pi case | Native |
| --- | --- |
| waits for the tasks an answer's hooks ask for, busy until they end | Same: answer stored, generation `waiting` in `drain` on its foreground child, conversation busy (`inbox` queues), completed with the answer afterwards; inspection shows phase `drain`, supported. |
| ends the run without a hook / after a hook that asks for nothing | Same; a tool-calling answer does not ask. |
| reports broken requests and hooks and creates the rest | Same: built-in task, uninstalled task, unknown initial phase, malformed return and a throwing hook are each reported with their extension; the valid request is created. |
| creates from the installed definition, `initial()` once, off the line | Same (`initial` counted once). |
| lets a hook read the run's history | Same, `first`..`last` across a tool round. |
| asks again after a crash before the tasks exist, never once they do | Same: SIGKILL inside the hook (SQLite child process, memo first writer kept, outside effect twice, no second provider request); close in `finish` asks again on Memory and SQLite; close in `drain` keeps the task and never asks again. |
| ends an answered run completed once `finish` was cut off the restart limit | Same outcome; Memory crash image and SQLite SIGKILL, reported through the agent source's sink instead of `task_interrupted`. |
| ends normally when one of its tasks is aborted on its own | Same (`aabort_task` on the child). |
| asks after a terminate round; handoff/turn-limit cases | Open: native terminate rounds block (DE25). |
| queued input placed after the tasks; reset queued during the tasks; inputs `done` at the answer; fork; continue after a failed run | Open: these need a product run with an agent source. Product sessions pass none (DE21c boundary); a product generation that would hold faults instead of ending its run early. |
| Stop while the hooks or the tasks run | Abort handler ends `aborted` without a run failure; native has no public abort of a generation outside provider phases, so no test reaches it. |

Coordinator decision (2026-12-02): product (catalog) runs keep refusing in
`hold_run` until DE25 wires the product agent source; DE22d2 does not hold
them with a partial product boundary.

On the DE23 base the generation reads the scheduler's agent source
(`_Generation._source`, DE23b) for `afterRun` selection, the `finish` hooks
and the cut-off report; the tool-wait check it shares with the run-end wait
lives in `scheduler_tool_admission`. Carry review round 1 (one Warning):
the host wake projection did not count a migrating version 1 generation as
work, so a host could treat an upgraded store as idle; it now does (one
failing-first wake assertion, Memory and SQLite).

All 19 cases fail without the change (the module present but not wired:
`afterRun` refused as unadapted). The DE22a refusal case now uses
`onYield`.

Review round 1 (one Critical, one Warning): the pinned manifests missed
the new module and the final doc digests (regenerated after the last
edit); a version 1 record holding a plain `finish` or `drain` checkpoint
was migrated and run, since those checkpoints carry no frame version. Run-end
phases are now read only in version 2 records: such a record is not
migrated and reads as unsupported (one failing-first case, Memory and
SQLite); the run-end wake also skips it, a guard no test drives. Review
round 2: SUGGESTIONS_ONLY, this wording.
The full durable run also showed settle reading the agent on every
successful response; it now asks only for a final answer, as Pi does.

### What DE25 adds on top

DE25 needs `pi.generation` version 2 as DE22d1 left it, plus:

- `pi.tool` version 3 with the `unoffered` input flag (Pi settles a call
  its request did not offer in a tool task, through `afterTool`), migrating
  stored native `pi.tool` version 2 records; `generation_migrates` has a
  sibling for the tool kind only then.
- Under `pi.generation` version 2: unoffered calls kept in the round (Pi's
  sequential `pending`, flagged in their slots), so `_tool_round` stops
  writing `tool_unavailable` itself. Pi made this the reason for version 2;
  native already reads version 2, so no further generation bump is needed
  as long as both land before a release (pipy has no released stores).
- Terminate rounds that end the run (`reason: "terminate"`, `last` the
  newest result or the handoff's reset) must go through
  `generation_run_end.finish_checkpoint` like the answer does
  (`Held.finish`).
- A product run with an agent source must hold the run as Pi's
  `holdRun` does: settle its inputs `done` at the answer, keep `pipy.run`
  active-for-afterRun, and apply the final boundary in `drain`'s ending
  commit (`hold_run` refuses it until then).

## DE22a acceptance

`tests/durable/test_durable_hooks.py` runs a fixture task over Memory and
SQLite. Three extensions' handlers compose in order; the throwing one is
reported with its extension and the next one runs; a failing report sink
does not fail the phase. A handler that raises while the invocation is
cancelled (session close) propagates: it is not reported, the later
extension's handler does not run and the task stays pending at its
checkpoint. A hook's `memo` races the task's own `memo` on one key and both
get one winner. On SQLite a hook evaluates two contending memo candidates,
the process closes before the consuming commit, and on reopen the hook runs
again and gets the original winner, which the consuming commit stores. Hook
reads return the task conversation's raw entries and `None` for an entry of
another conversation; a bad id or a `conversationId` query raises
`TypeError`. Selections that are not mappings of names to callables, that
name another task's hook, or that name a Pi hook native has not adapted
raise `UnadaptedHook`; a phase that meets one faults with that message
before any handler runs. A generation with an agent source refuses in
prepare, before any provider request, when the agent selects a `pi.generation`
or `pi.tool` hook native has not adapted; the task faults with the hook's
name (four cases, which fail without the prepare check). Without `hooks.py`
the test file does not import.

Review round 1 found two defects, fixed with failing-first cases: a
recovered generation at `request` sent its provider request although the
agent now selected an unadapted `pi.generation` hook (the check ran only in
prepare); the request phase now checks before dispatch. And a hook's
handler dict stayed the caller's object, so a change after install altered
what a phase selected; `Hook` now copies a dict into a read-only mapping.
The tool half of the first finding (a recovered tool task skipping the
check) is closed by DE22b, whose tool phases check their hooks.

Native keeps one deviation in the reads: `HookApi.memo(name)` returns
`None` when nothing is stored (Pi returns `undefined`), so a stored JSON
`null` and an absent memo read alike; with a candidate the result is always
the stored value.

## DE22b acceptance

`tests/durable/test_tool_hooks.py` runs real generations and tool tasks
that share one agent source. Over Memory and SQLite: three `afterTool`
handlers compose on an executed result (the throwing one is reported with
its extension), and the result entry and the next provider request carry
the transformed result; the first `beforeTool` block wins, a throwing one
blocks with its message, the tool never runs and `afterTool` sees code
`blocked` with the arguments; replaced arguments reach the tool and the
next handler; replaced arguments the schema refuses settle
`invalid_arguments` without running the tool, and a malformed decision
blocks; a tool task without an agent source runs no hook. On SQLite after a
process kill inside an unsafe tool, recovery writes the `interrupted`
result through `afterTool`; a transform that clears its error flag is
reported and dropped.

Crash in a hook before the consuming commit: a child process runs a
generation whose `afterTool` hook stores a memo, appends a line to an
outside file and SIGKILLs itself (blocking until the signal lands). No
result entry exists after the kill. On reopen the hook runs again, gets the
child's memo and the outside file has two lines: the documented replay,
not exactly-once. A replay-safe tool runs again under its stable key (two
calls, one application); an unsafe one ends `interrupted` without running.

Unadapted hooks in recovery: a store killed after the tool intent reopens
with a registry whose extension adds an unknown `pi.tool` hook; the tool
task faults with the hook's name, no handler runs and the tool does not run
again.

All 20 cases fail on the DE22a code (the tool task takes no agent source).

The two DE22 preparation cases in `test_transform_replay.py` stay as
kernel-level fixtures; the product cases above replace their "Product hooks
wait for DE22" boundary. Not covered by a test yet: the restart-limit
salvage rule (hooks at the limit, none beyond it).

Review round 1 found seven defects, fixed with failing-first cases (14
cases fail on the round-0 code): a generation whose agent selects
`pi.tool` hooks ran tools through a tool task without its agent source
(none or another one); it now refuses in prepare unless a tool task
definition took the source. `afterTool` handlers got the intent's live
arguments (an edit faulted the receipt commit after an unsafe effect) and
the live result (an edit before a throw survived); each handler now gets
detached copies. A block reason over the canonical string limit faulted the
task; it is cut to 16,384 characters. `{}`, `{"block": None}` and
`{"arguments": None}` let the call run; a decision must now be exactly one
string `block` or object `arguments`, else it blocks. The docs now say a
throwing `beforeTool` blocks without a report, as in Pi. The call and
execute phases sampled the restart policy twice, so a limit changed in
between could skip the hooks at the salvage threshold; each phase now
decides once (no test: it needs a policy change between two commits of one
phase).

## DE22c acceptance

`tests/durable/test_generation_hooks.py` runs real generations with an
agent source over Memory and SQLite. Three `beforeProviderRequest` handlers
compose (the throwing one is reported, the last sees the first's
replacement), the wire body carries the replacement and the saved request
does not. A non-dict, a non-request payload, an extra key and a payload for
another model are each reported and dropped, and the request goes out
unchanged. Each round's request runs the hook. On SQLite a hook that is
waiting when the session closes raises under cancellation: nothing is
dispatched and nothing reported; on reopen the hook runs again on the
recovered attempt, reads the first run's memo and its replacement is sent.
All 13 cases fail without the change.

Native difference: Pi passes the provider body pi-ai built and runs the
hook again whenever pi-ai rebuilds it within one attempt; native passes the
`ProviderRequest` its providers build the body from, once per attempt.

## Review round 2 (DE22a and DE22b fixes)

Five findings. The binding guard proved only that some tool task definition
took the agent source, not that the scheduler ran it; a definition built
with the source and a different installed one ran the tool past a blocking
`beforeTool`. Each built-in definition's source is now registered by its
phase callable (a published definition keeps callback identity), and a tool
task reads the hooks of the source of the `pi.generation` definition the
scheduler runs, at each phase; one with a different source of its own
faults before running anything. The prepare-time binding flag is gone.
`afterTool` copied raw model arguments with the durable JSON codec, so an
integer beyond 2⁵³ faulted the task before the hook; the copy is now a deep
copy. A recovered poll refused for an unadapted hook left its remote job
running; the refusal now cancels it first (no test: it needs a deferred
provider fixture with a saved handle). An empty handler mapping no longer
counts as a selection. The CHANGELOG describes the recovered-request check
and the source rule. Seven failing-first cases cover the first, second and
fourth finding.

## Review round 3 (DE22c and the round-2 fixes)

Six findings, fixed with ten failing-first cases. The source was bound only
to the original `prepare` callback, so wrapping it (as scheduler tests do)
lost the tool hooks: every generation callback is now bound, lookup skips
callbacks that cannot be weakly referenced or hashed, and a generation built
with an agent records `"agent": true` in its support descriptor, so a tool
task whose running generation cannot resolve its source faults instead of
skipping hooks. `beforeProviderRequest` handlers got the live model spec and
request (an edit before a throw leaked into later handlers and rounds); they
now get deep copies. A replacement with invalid fields stopped dispatch
without a report; it is now validated with `snapshot_provider_request`
(using the saved request's client identity) and an invalid one is reported
and dropped; the outgoing client identity is kept. A poll of a deferred
request ran the transform although it sends no request; it now only checks
the hooks (no test: no deferred-provider fixture in this suite yet).
`afterTool`'s raw-argument copy recursed; each handler now gets the model's
arguments parsed again (falling back to the raw text when even parsing
exceeds the recursion limit).

This is the third round reporting the agent-source binding class. The
contract is now written down in [hooks](../durable-hooks.md#adapted-hooks):
one agent source per harness, read by tool tasks from the running
generation definition, fail closed when it cannot be found.

## Review round 4 (the round-3 fixes)

Eight findings, several caused by the round-3 fixes. A generation whose
callbacks resolve to different agent sources used the first one; the tool
task now faults. The round-3 deep copies broke on a catalog spec's
`MappingProxyType` and on the client identity's sentinels; the spec's
mappings are now copied read-only and the request goes through the
canonical codec with the live identity and header callback kept. The
validated replacement (duplicate tools removed) is now what later handlers
and the provider get. A blocked call whose arguments held an integer beyond
2⁵³ faulted when copied through the durable codec; hook views now use an
iterative plain-JSON copy. `ToolExecutor.validated_arguments` now turns a
parser `RecursionError` into a malformed-argument result (this Python's
parser does not hit it at 200,000 levels, so that case passes without the
change). The deferred poll repair got its two regression tests (no transform
on a poll; a refused poll cancels its saved job), and the CHANGELOG states
both rules. Seven of the nine new cases fail on the round-3 code.

The review budget ends here: rounds 3 and 4 were driven partly by the
previous round's fixes (self-inflicted churn), so further findings are
reported, not iterated.

## Review round 5 (final, parked)

Seven findings; fixed with failing-first cases where cheap: cyclic
`beforeTool` arguments looped forever in the iterative copy (now refused,
so the call blocks; the old code hangs), replaced arguments with an integer
beyond 2⁵³ faulted at the intent (now `invalid_arguments` through
`afterTool`), nested mappings of the model spec were shared between handlers
(now deep-copied), the `tools.py` digest in `tool-details-abi-inventory.json`
was stale (so were `generation.py`, already on the base, and
`automation/durable_output.py`, untouched here; all three are refreshed so
`durable_details_comparison.configuration()` passes), and the docs now say what `afterTool` sees for a refused
replacement.

Parked (reported, not fixed; the loop is in self-inflicted churn around
detaching hook inputs): a handler that bypasses `frozen` with
`object.__setattr__` on the payload's live `ClientIdentity` can change the
identity sent with that attempt; and the canonical round trip that detaches
a replacement refuses numbers outside the durable domain (for example a
hook-added tool schema `minimum` beyond 2⁵³), so such a replacement is
reported and dropped instead of sent.

## Carry review (2026-12-02, on main after DE19c and DE21)

One review of the carried range. Seven findings, fixed with 13
failing-first cases (Memory and SQLite where a session runs):

- A handler raising `CancelledError` itself escaped the phase and failed
  the Session during an abort. It now counts as a handler error
  (`HookCancelled`). A real cancellation of the phase task still
  propagates.
- The tool task took the source of any bound callback. A definition whose
  own callbacks were all wrapped borrowed the source of one phase spliced
  in from another definition, and ran past its blocking `beforeTool`. A
  source now counts only when it is bound to more than half of the
  definition's callbacks; otherwise the tool task faults.
- A `beforeTool` error whose `__str__` raised was reported and the call
  ran. It now blocks, with the error's type name as the reason.
- A model spec with a nested `MappingProxyType` (`compat`) made every
  `beforeProviderRequest` handler fail its copy. Nested mappings are now
  copied read-only.
- Replaced arguments with a non-string object key faulted the task in
  validation. They now block, like arguments that contain themselves.
- A value shared by two fields of the replaced arguments was refused as a
  cycle. Only a container on its own path is refused now; a shared one is
  copied into each field.
- The docs said a tool task checks its hooks at each phase. `settle`
  neither runs nor checks hooks; the docs now name `call` and `execute`.

## Confirmation review (2026-12-02)

One confirmation review of the carry fixes. Three findings, fixed with
failing-first cases (Memory and SQLite for the first two):

- The callback majority still let a wrapped generation borrow another
  definition's source: one foreign callback registered under several unused
  phase names outnumbered the wrapped own callbacks, and the tool ran without
  the running generation's blocking `beforeTool`. The majority rule is gone.
  The source is now resolved only for the exact bound definition (name,
  version, initial, phase map, abort, migration, support); any other
  definition that claims an agent or reuses a bound callback faults the tool
  task. A host that wraps one phase of an agent generation therefore faults
  its tool tasks instead of keeping its hooks.
- A `beforeTool` error whose `__str__` raised `CancelledError` escaped the
  block decision and the tool ran. The formatter's `CancelledError` now
  falls back to the type name; a real cancellation of the phase task still
  propagates.
- A list or tuple `compat` reached `beforeProviderRequest` handlers
  undetached, so a dictionary edit inside it leaked to the next hook. Sequences
  are now copied with read-only mappings inside.

The review of these fixes found two Warnings, fixed without a further round:
the support descriptor was compared with Python equality (`1.0` and `True`
matched), now as durable JSON like `DefinitionBinding.matches`; and the
details inventory still pinned the previous `generation.py` digest.
