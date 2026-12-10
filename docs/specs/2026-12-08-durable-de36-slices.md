# DE36 — Python codemode replay, catch-up barrier and divergence

Target: Pi durable `v1.5.0` (`f9a26365568127461c47a07a37dcb42c140a3ac5`),
package `packages/durable`: the rerun half of `src/codemode/codemode.ts`
(`CodemodeCall`: `execute` from the found journal on, `checkFingerprint`,
`onCall`, `deliverReplayed`, `onIdle`, `release`, `earlier`, `launch`,
`diverge`, `fail`, the `during` check after `run.result`, `describe`,
`sameJson`), the nested-call key it reattaches to
(`src/harness/tool.ts`: `NestedCallDoc`, `executeTool` with `key`), tests
`test/codemode.test.ts` (the restart, divergence and rerun cases listed
under each slice) and `test/harness-nested-tools-restart.test.ts` (owned
calls across a restart). `packages/codemode`'s `deliver` ordering is
DE35a's and is not touched.
Plan row
[DE36 / DE35](2026-10-19-durable-execution-plan.md#milestone-c-full-workflows-python-codemode-and-host-facilities),
parity rows P36 (replay, barrier; DE35 brought the start, journal and
gate) and P37 (divergence and module refusal before new effects, existing
nested calls replayed, unfinished and abandoned children cleaned up).
DE36d's evidence passes both at branch level; they close with the
delivered revision's gates. P38 and P39 stay with DE37 and DE38. Docs:
[durable tools](../durable-tools.md) (the durable codemode recovery
section becomes the codemode recovery guide) and
[Python codemode](../codemode.md).

Builds on [the DE35 spec](2026-12-08-durable-de35-slices.md), whose
decisions 1–33 stand; "DE35 decision n" below refers to them. DE35a, DE35b
and DE35c are implemented on the base of this spec (`8ee8c93e`), so DE36
depends on no open DE35 work.

Paths below are relative to `src/pipy_harness/native/`.

## What Pi's durable code mode does on a rerun

1. **A rerun starts the VM from the pin.** `execute` reads `start`,
   `journal.entries` and `firstIssued` in its first commit. `rerun` is
   "a start was there"; `replaying` is "the journal has entries";
   `durableIssued` starts at the highest recorded count. The version and
   deadline refusals come first (DE35); then the VM starts from `start`
   with the remaining time as its timeout.
2. **The fingerprint gates the rerun too.** `checkFingerprint` compares a
   recorded fingerprint with the VM's: another one stores "The script
   cannot resume: the sandbox changed since it started (<old> -> <new>)."
   and aborts the VM; a missing one (the restart came before its commit)
   is recorded. Nothing is delivered or admitted before the gate opens.
   Then a replaying rerun delivers, a rerun without journal entries waits
   for the script's first acknowledgement, a first run releases.
3. **Replay delivers the journal in journal order.** `onCall` looks the
   call id up in the journal. A journaled global is checked (target,
   name, `sameJson` arguments) and answered with its recorded outcome; a
   journaled tool call is checked for its target and answered by
   `executeTool(name, args, {key: "c<id>"})`, which returns the stored
   result of the call an earlier attempt made under that key (or waits for
   it if it still runs, or refuses another tool or other arguments).
   `deliverReplayed` delivers entry `k` as result `k` with its recorded
   `at` once the VM has issued its id and its outcome is ready; a later
   entry never overtakes an earlier one, whatever order the outcomes are
   ready in. Calls the journal does not have are held.
4. **The catch-up barrier.** `onIdle(seq, issued)` of a rerun compares
   every count an earlier attempt recorded (`firstIssued` for `seq` 0,
   entry `seq`'s `issuedAfter`): another count diverges, a missing one is
   recorded with the next commit. While replaying, an idle with `seq` equal
   to the number of replayed deliveries means the VM processed everything
   delivered and waits: if the next entry's id is above `issued`, the
   script waits without making a call it made before and diverges; after
   the last entry's acknowledgement the call goes live (`replaying =
   false`, pump, `release`).
5. **Release checks every held call first.** When the replay goes live (or
   a rerun without entries acknowledges its first run), every count
   matched, so the script has made every call an earlier attempt could
   have admitted (DE35's launch gate). `release` checks each held call,
   whatever its target, against the call an earlier attempt admitted under
   its key (`earlier`: the `NestedCallDoc` of `c<id>`, then the task's
   input), and diverges at the first one that is another tool, other
   arguments, or a tool where the script now calls a global; only when all
   pass do the held calls launch, each once its count is committed. A
   held call that matches launches through `executeTool` with its key and
   so reattaches to the earlier call instead of making a new one.
6. **Divergence ends the call before any new effect.** `diverge(message)`
   stores "The script took a different path when resumed after a restart:
   <message>" once (`decide`) and then aborts the VM with an error the
   script cannot catch; nothing more launches (`stopped`). Messages name
   the call with `describe` (`tools.<name>(<JSON>)`, `<global>(<JSON>)`).
   A key refusal from `executeTool` during replay or launch diverges; an
   error while the call is being aborted fails the call instead.
7. **Ending too early is a divergence.** After `run.result`, a rerun whose
   `during.seq` is within the replayed part diverges ("it ended after
   result <seq>, where it went on before") when the earlier attempt had
   acknowledged that result, or had journaled a call with an id above
   `during.issued`.
8. **A sandbox closed by the host decides nothing.** A run aborted by
   something other than the call's own controller (the host closed the
   sandbox while shutting down) stores no outcome and throws, so a later
   attempt replays the script.
9. **Cleanup is the harness's.** Nested calls still running when the
   script ends, or that an earlier attempt admitted and the rerun never
   made again, are aborted when the codemode call settles (`settle`,
   `abandonOnRestart`).

## What main already has

- **The deterministic run (DE35a).** `codemode/deterministic.py`
  `start_script(...) -> ScriptRun` with `deliver(seq, now, call_id,
  outcome)` (results applied in `seq` order whatever order they arrive
  in), `cancel()` ending the run as `aborted` past any `try`, `finished`,
  `outcome` with `during`, the fingerprint in `on_started`, idles with
  issued counts. Pinned by `tests/test_native_codemode_deterministic.py`.
- **The first attempt (DE35b).** `durable/codemode_journal.py`
  `CodemodeCall`: start pin, fingerprint recorded before any admission,
  the pump (one commit in flight, results and counts in one commit,
  delivery after commit), the launch gate (`_launch_covered`), tool calls
  through `DurableNestedCalls.execute(name, args, key=f"c{id}",
  signal=stop)`, globals answered from the start record and journaled,
  `_decide` storing an outcome once, version and deadline refusals, and the
  interim refusal of every rerun (`INTERRUPTED`, DE35 decision 22) without
  a worker. `durable/codemode_docs.py`, `durable/codemode_tool.py`.
- **Evidence (DE35c).** `tests/fixtures/durable/codemode-journal-v1`
  (first-attempt traces, the four SIGKILL cuts ending in the interim
  error), 13 declared differences, the "Durable codemode recovery"
  section of [durable tools](../durable-tools.md).
- **Keyed nested calls and their recovery (DE24, DE25d).**
  `durable/tool_nested.py`: a key already made returns that call (stored
  result, or the running task once it ends) when tool and arguments match
  and raises `NestedCallRefused` otherwise; `NestedWaitCancelled` ends a
  wait without ending the call; `end_nested` ends live calls below a
  settling caller, abandoned ones with `abortReason: "restart"` when the
  caller is not replay-safe (the codemode tool is).
- Not on main: replay, the barrier, release on a rerun, `earlier`,
  divergence, the end-too-early check, the distinction of a run the host
  ended, a fingerprint check on a rerun (there is no rerun with a worker).

## Slices

| Slice | Scope | Depends on | Status |
| --- | --- | --- | --- |
| DE36a1 | DE36a's replay part: pinned limits and deadline with the legacy refusal (decision 9); a rerun with journal entries starts the worker from the pin; the fingerprint checked (another one: stored refusal, run cancelled; also when the run ended before the check) or recorded before anything is delivered; journal-order delivery (decision 1), globals from their recorded outcome, tool calls reattached only to an existing key read first with `admitted_call`, journaled refusals answered again (decisions 2, 5, 6); the barrier (decision 3); divergence stored before the run is cancelled (decision 4's first paragraph); a script ending within the journal completes; the narrowed interim (decision 11); the journal guard (decision 4 (c), its last sentence); the polling waits that pass a work-raised `TimeoutError` (decision 4, taken from DE36a2 in review round 6). | main (DE35b) | Done (branch `durable-de36a-1209`) |
| DE36a2 | The rest of DE36a: decision 4 (a)–(e) and decision 16 — `DurableNestedCalls.stop` under the admission lock, `on_finished`, per-call admission reports and the closing commit that waits for them and the pump and runs `end_nested`, `_fail` as a decided outcome with the fixed text and the closing commit's failure handling, the scheduler's signal of a running invocation whose row another commit made terminal, `TaskSignal.claim()` and the port's `cancel_event`; DE36a acceptance's bullets "The guest's finish", "Stop against scheduling", "Closing after a held pump commit" (the wait; the guard is DE36a1's), "Reattachment errors" and "Children end with the attempt", and the manifests pinning the scheduler rehashed. | DE36a1 | Done (branch `durable-de36a2-1209`) |
| DE36b | Release on a rerun: `earlier` for every held call in one read, reusing DE36a's `admitted_call` (decision 6), release after the replay caught up and, for a rerun without entries, at the first run's acknowledgement (decision 7); held calls that match launch and reattach by key; live continuation after the replay; the interim refusal and `INTERRUPTED` removed. | DE36a2 | Done (branch `durable-de36b-1209`) |
| DE36c | The divergence and cleanup matrix: Pi's divergence cases (other count, other global arguments, other target, other arguments at an admitted key, every held call checked before any launch, no call of a diverging replay admitted), the end-too-early check (decision 8), a run ended from outside (decision 10), the cleanup cases of decisions 4 and 16 (calls running when the script ends, calls of an earlier attempt the rerun never made), no launch after the script ended (decision 4's boundary: a call launched before the end whose admission is still in flight is admitted and then ended in the closing commit), the module-version refusal of a rerun. | DE36b | Done (branch `durable-de36c-1209`) |
| DE36d | Evidence and docs: restart stress with the real guest (decision 13), the native replay fixture `codemode-replay-v1` with its manifest and declared differences, the codemode recovery guide in [durable tools](../durable-tools.md) and [Python codemode](../codemode.md); P36 and P37 pass at branch level. | DE36c | Done (branch `durable-de36d-1210`) |

Order: a (a1, then a2), b, c, d, each after the one before; each is sized for about one
worker run. The DE35 outline cut DE36 into three slices; this spec keeps
its a and b and splits its c into DE36c (behaviour) and DE36d (stress,
fixture, docs), because the stress harness and the fixture are a worker
run of their own, as DE35c was. The outline put the fingerprint refusal of
a rerun into c; it moves to DE36a, because DE36a is the first slice that
starts a worker on a rerun and must not deliver before the check.

### Pi's cases by slice

| Pi case (`codemode.test.ts`) | Slice |
| --- | --- |
| resumes a script after a restart without running its finished calls again | DE36b (a cut where every call is journaled: DE36a) |
| replays results in the order they arrived, not the order the calls were made | DE36a (decision 12) |
| journals globals with their results and hands a replay the recorded ones | DE36a (decision 14) |
| keeps the script's clock and randomness across a restart | DE36a |
| records a count the live run never recorded as soon as a replay acknowledges it | DE36a (record), DE36b (going live) |
| ends the call when a resumed script made a different number of calls than before | DE36a |
| ends the call at once when a resumed script waits without making a call it made before | DE36a |
| ends the call when a resumed script calls a global with other arguments | DE36a |
| refuses to resume when the sandbox's fingerprint or the code mode version changed | DE36a (fingerprint), DE36c (version on a rerun with a journal) |
| times a script out across a restart, without admitting new calls | DE36a (remaining time on a replaying rerun) |
| checks a rerun's calls against an earlier attempt's before admitting any later call | DE36b |
| ends the call when a rerun's first run makes fewer calls than an earlier attempt admitted | DE36b |
| ends the call when a resumed script makes a call an earlier attempt admitted with other arguments | DE36b |
| admits no call of a diverging replay, even one the script never made before | DE36c |
| ends the call when a rerun makes a global call where an earlier attempt made a tool call | DE36c (decision 14) |
| checks every call a rerun holds before launching any of them | DE36c (decision 14) |
| ends the call when a resumed script ends where it went on before | DE36c |
| ends the call when a resumed script ends before calls the live run made, even without a recorded count | DE36c |
| ends the call when a rerun without journal entries ends in its first run, where it went on before | DE36c |
| stores no outcome when the host closes the sandbox, and replays the script after a restart | DE36c (decision 10) |
| aborts a call still running when the script ends | DE36c |
| admits no call once the script has ended, even one it made before ending | DE36c (DE35b's test kept if it has the case) |
| keeps a global's undefined result undefined, live and replayed | DE36a (`None`, decision 14) |
| drops a global's result that arrives after the script finished | Not ported: discovery globals answer synchronously (decision 14) |

`harness-nested-tools-restart.test.ts`'s replay-safe caller cases are
DE24/DE25d's and stay green; DE36c adds the codemode-owned ones.

### Items earlier slices deferred to DE36

| Deferred item | From | Slice |
| --- | --- | --- |
| Interim refusal of every rerun (`INTERRUPTED`) | DE35 decision 22 | DE36a narrows it, DE36b removes it |
| Fingerprint refusal on a rerun | DE35 outline (c) | DE36a |
| "Fail before effect on unsupported nondeterminism": the barrier | DE35 deferred items, decision 8 | DE36a (barrier), DE36c (matrix), DE36d (stress) |
| Replay must deliver in journal order, not call order | DE35 decision 32 | DE36a |
| A missing `args` compared with arguments that fail the same check | DE35 decision 29 | DE36a (decision 5) |
| A key refusal from `execute` must stay uncatchable for the script | DE35b review round 2 | DE36a (it diverges) |

### Overlaps

| Area | Other work | Who takes what |
| --- | --- | --- |
| Nested call admission, recovery, `end_nested` | DE24, DE25d, DE31j | DE36 calls `DurableNestedCalls.execute(..., key=...)` and changes `durable/tool_nested.py` in three bounded ways (and `durable/tool_conversations.py`'s `_run` in the same way as `_waited`): a read-only `admitted_call` (decisions 2, 6, DE36a), the polling wait that passes on a work-raised `TimeoutError` (decision 4), and a per-call report of a passed admission (decision 4, DE36a), and nothing else: `execute`'s `signal`, `join` and `end_nested` keep their contracts; the codemode attempt calls `end_nested` in its closing commit (decision 4). DE24/DE25d's tests are the guard. |
| Deterministic run (`codemode/deterministic.py`, worker, prelude) | DE35a, done | No worker or prelude change (decision 15). DE36a adds the host-side `on_finished` callback (decision 4); DE36c may add a host-side field to `ScriptOutcome`/`ScriptRun` (decision 10). |
| The durable store, result mapping, output files, details | DE37 | Not touched. DE36's tests vary a rerun through `start.store` written directly into storage, as Pi's tests do, which `load()` already reads (DE35b passes `start["store"]` to the run). |
| Globals with effects, `models.*` | DE38 | Not added (decision 14). |
| Scheduler, session core, restart limits | — | `durable/scheduler.py` signals a running invocation whose row another commit made terminal, and `_Tool.run` (`durable/tool_execution.py`) checks its signal as the last step before `invoke` (decision 4, DE36a); otherwise not changed (DE35 decision 12 stands). |

## Design decisions

Decided here without an owner question; a later slice that changes one
records why. Numbered from 1 for this spec.

1. **Replay order is the journal's.** Entry `k` is delivered as result `k`
   with its recorded `at`, only after the run issued its id and its
   outcome is ready, and only after entry `k - 1`. The attempt keeps
   `replayed` (the entries as found), `replay_index` (id → position),
   `next_replayed` and `ready` (id → outcome), as Pi; all of it is touched
   only on the attempt's loop (DE35 decision 21).
2. **Reattachment never admits; the key decides first.** A journaled
   tool call is answered as the first attempt answered it, and what the
   first attempt did is read from storage before the replay's arguments
   are looked at: the attempt reads `c<id>` with `admitted_call` (decision
   6, added in DE36a) before `_argument_refusal`. (a) The key exists: the
   first attempt admitted a call, so its arguments were valid. Replay
   arguments that `_argument_refusal` refuses, another tool, or other
   arguments diverge ("call <id> is <describe>, but was
   tools.<name>(<JSON>)"); a refusal is never delivered for an admitted
   key. (b) No key: the first attempt either refused the arguments itself
   (`_argument_refusal`, DE35 decision 29: answered without any admission)
   or never admitted the call. DE35b's tool entries carry neither the
   refusal nor the tool's name, and recomputing the refusal from the
   replay's arguments could hand the script another text than the one it
   caught before. DE36a therefore journals a locally refused tool call
   with the tool's name and its text (`"refusal": {"name": <tool>,
   "text": <text>}`, a pipy field Pi's journal has no need for, since Pi
   refuses no tool call locally). An entry without a key and with
   `refusal`: if the replay calls the same tool with arguments that are
   refused too, the recorded text is delivered and nothing is called;
   another tool, or valid arguments, diverge ("call <id> is <describe>,
   but was tools.<name>(...) with arguments that were refused"). An entry without a key and without `refusal` (a
   call never admitted) diverges ("call <id> is <describe>, but no call
   was admitted for it"). So a replay never creates a nested task before
   the barrier. A DE35b journal never gets this far: decision 9 refuses
   every DE35b start (no pinned `limits`) before any worker starts, with
   the legacy text, so the missing-evidence divergence applies only to
   starts eligible to replay (a call never admitted). Only in case (a) with matching arguments does it call
   `DurableNestedCalls.execute(name, args, key=f"c{id}", signal=stop)` on
   a thread of its own with `reattach=True`, which returns the stored
   nested result without running the tool again; a key without a stored
   result answers from its child's row (ended or held) and a child still
   to run is refused, never scheduled (review rounds 11 and 13). A
   `NestedCallRefused` it raises diverges with its message; a
   `NestedWaitCancelled` means the call stopped meanwhile. Any other
   error goes through `_fail`, as every other unexpected error of an
   attempt does, which decision 4 makes a decided outcome: the error
   result is stored in the closing commit and the call settles with it
   (no replay). Only a host that is closing interrupts instead: when the
   tool call's own cancel event has fired, the attempt stores nothing and
   raises as DE35 decision 28 (the next attempt replays), the path
   decision 10 also takes. The outcome
   is mapped by DE35b's `_outcome_of` from the start's `structured` flag,
   so a replay hands the script what the first run handed it.
3. **The barrier checks every recorded count, live or replaying.**
   `_on_idle` of a rerun compares `seq <= len(replayed)` against
   `firstIssued` or entry `seq`'s `issuedAfter` before anything else, and
   records a missing one through the pump. Pi's messages are kept
   verbatim: "its first run made <n> calls, where it had made <m>", "after
   result <k> it had made <n> calls, where it had made <m>", "it waits
   without making call <id>, which it made before".
4. **Divergence stores first, then cancels.** `_diverge(message)` sets the
   ended outcome, stores it through `_decide` and only then cancels the
   run (`ScriptRun.cancel`, uncatchable, DE35 decision 11); a failed store
   fails the attempt. From the moment `_ended` is set the attempt is
   `_stopped`: no delivery, no launch, no commit of the pump. Pi's message
   prefix is kept verbatim. The stop event is set together with
   `_ended`, before `_decide`'s commit.
   **No launch after the stop; live children end with the attempt.**
   Pi's boundary is the launch: once `stopped`, the attempt launches
   nothing, and the call's settlement aborts every nested call still
   live. Native settlement cannot be relied on for that: `_Tool.run`
   awaits `nested.join()` (every child's whole run) before it saves the
   receipt and reaches `end_nested`, so a child that runs until it is
   aborted would hold the call for ever; and a plain abort mark does not
   settle a nested child under a live, unmarked parent. DE36a therefore
   ends the children itself, with the authority settlement already uses.
   (a) Every launch, replayed reattachment and released held call checks
   `_stopped` on the attempt's loop before it starts, and the stop event
   is `execute`'s `signal` (DE25d's contract, unchanged). The attempt
   sets that event through `DurableNestedCalls.stop(event)`, which sets
   it under the same `_lock` that `execute` holds while it checks the
   signal and schedules `_call`; so a call is either scheduled before the
   stop (its admission is waited for in (c) and the child ended in (d))
   or sees the stop and admits nothing, with no interleaving between. (b) The stop is
   set on every way the attempt ends: an outcome it decides (divergence,
   refusal, timeout, fingerprint), the script's finished run, and an
   unexpected error (`_fail`). The finish is fenced where it happens:
   `ScriptRun.finished` turns true on the run's I/O thread, before the
   attempt hears of it, so the attempt passes the run a callback
   (`on_finished`) that the I/O thread calls at the moment it decides
   the run is over, on every terminal path (the guest's `done` line, a
   timeout, a protocol error, the worker's exit, a cancel), before it
   kills the worker, collects diagnostics or sets `finished`, and the
   callback sets the stop through
   `DurableNestedCalls.stop(event)` under the admission lock. Stop and
   finish are therefore one ordered transition: by the time anything can
   see `finished`, no `execute` can schedule a child. A launch that checks
   `_stopped` before the finish and resumes inside `execute` after it
   therefore meets the stop under the lock and admits nothing; one
   scheduled before the finish is a call the running script launched,
   handled by (c) and (d). This adds a host-side `on_finished` callback
   to `ScriptRun` (`codemode/deterministic.py`), no worker or prelude
   change. **An unexpected error is a decided
   outcome.** DE35b's `_fail` reraised, so `_PinnedPort` and `_Tool.run`
   stored a failed receipt in a commit of their own; ending the children
   in yet another commit before it would let a crash in between leave a
   replayable call whose admitted children were already aborted, and a
   rerun could then see an abort where the first attempt saw a result.
   DE36a therefore stores the error as the call's result through
   `_decide`. The stored text is fixed, as `_PinnedPort` keeps a fixed
   durable cause and never an exception's text: "Code mode failed: an
   internal error ended the script." The exception's type and message
   are never stored or shown to the model (they may hold private data);
   it is stored in the closing commit together with the children's
   end, and the attempt returns normally, so `_Tool.run` saves that
   result's receipt. A crash before the closing commit leaves neither,
   and the reopen replays. Only a host that is closing interrupts instead
   (the tool call's cancel event has fired: nothing is stored, DE35
   decision 28, decision 10). A closing commit that fails is the
   session's failure for every exception but a cancellation: a storage
   failure fails the session as any failed commit does, and any other
   exception from the closing commit (its callback, for example
   `end_nested` failing while it stages the children's end, or the
   transaction's assembly after the callback returned), which would only
   roll the transaction back and leave the session open with `join`
   waiting on the live child, is passed to the session explicitly
   (`fail(error)`), so nothing waits and the reopen replays. A healthy
   close is not a failure either: a shutdown seals the commit line before
   it signals the tool, so the closing commit can meet
   `SessionClosedError` while the tool's cancel event is still unset; the
   attempt treats that as an interruption (nothing stored, DE35 decision
   28), so the close stays healthy and the reopen replays. A cancellation is not a failure: when an ordinary
   abort wins while the closing commit waits for the line
   (`InvocationEnded` at the scheduler gate, `ToolApiCancelled` at the
   tool API), the attempt ends without storing and the abort's own path
   settles the call and its children, as for any aborted tool call; the
   session stays open; because it is one commit,
   storage holds both the outcome and the children's end or neither,
   also when the commit reached storage and failed only before its
   acknowledgement (SQLite can do that): the reopen's first commit then
   finds `result` and returns it (DE35b), and otherwise replays. This
   holds while the call has restart budget left: when the reopen finds
   the budget used up, `_Tool.execute` ends the call with the
   restart-limit error before codemode reads `RUN_DOC`, as for every
   tool, and the stored result is not delivered (DE37a applies no store
   writes then). DE35b's tests that
   expected an invocation failure from an attempt error now expect the
   stored error result. **Errors must reach the attempt.** The two
   polling waits a worker thread uses, `_waited` in
   `durable/tool_nested.py` and `_run` in `durable/tool_conversations.py`
   (which carries the closing commit), poll `future.result(timeout=...)`
   and catch `TimeoutError` as "not done yet"; since Python 3.11 that is
   the builtin `TimeoutError`, so a commit or reattachment whose own work
   raises `TimeoutError` would be taken for a poll timeout, the loop
   would spin until the signal fires and the failure would surface as a
   cancellation, or never. DE36a makes both loops check `future.done()`
   on a poll timeout and, when the work has finished, return or raise its
   own result, so a work-raised `TimeoutError` reaches the attempt like
   any other error (and the closing commit's failure handling above).
   (c) Before its closing commit, the
   attempt waits until every tool call it launched has passed its
   admission (admitted, refused, or cancelled before admission;
   `DurableNestedCalls` reports this per call, one commit each), and
   until the pump's commit in flight (at most one, DE35b) has landed or
   failed; once `_stopped` is set the pump starts no further commit, and
   a journal change that finds `result` already stored in its
   transaction changes nothing. So no journal entry is written after the
   closing commit, whichever commit reaches the store first. (d) The
   closing commit runs `end_nested(tx, caller, restart=False)` for the
   codemode task: every live nested child, of this attempt or an earlier
   one, is settled `aborted` with the tool abort handler's terminal state
   (DE24c), deepest first. For an outcome the closing commit is the
   outcome's own (`_decide`, `_fail`'s included, or `_complete`). Then
   `join` (unchanged for every tool) returns, because each `_call` waits
   for a terminal row, and the result's receipt is saved. (e) A child whose
   row became terminal is never reserved by the owned driver (the
   reservation's existing check), so a child not yet dispatched never
   invokes its tool. A child already running is told to stop: DE36a
   makes the scheduler, when it publishes a commit that made the row of
   a task with a running invocation in this process terminal, signal that
   invocation's `TaskSignal` as it does for an abort mark (`_observe`
   signals only nonterminal marks today); its late commits meet the
   terminal row and change nothing. This is a general fix: `end_nested`
   at any settlement has the same gap. **The fence at the tool port.**
   Between reservation and the tool's code lie `_Tool.run`'s checks,
   `_transport` (building the environment) and the hand-off through
   `owned_call` to the worker that enters the port; any check before the
   last of these leaves a window, and so does a plain read of the
   signal (the worker can read it unset, pause, and enter the port after
   the publication). DE36a makes the port's entry a claim: `TaskSignal`
   gets `claim()`, which under the signal's own lock returns false if
   the signal is set and otherwise records the invocation as entered;
   the worker calls it as the last step before it calls the tool port
   and enters only on true. The scheduler sets the signal of a task
   whose row a published commit made terminal under the same lock,
   before the publication returns (only for a task ended by another
   task's commit, such as `end_nested` in the caller's commit; a task
   that publishes its own terminal outcome keeps today's behaviour, its
   signal staying unset until its phase returns and retires), and in
   that same locked step it sets
   the cancellation state the port actually reads (`ToolContext.
   cancel_event` of the claimed invocation), which today an asynchronous
   watcher in `_transport` copies over later; the watcher stays for
   other cancellations. The two are therefore totally ordered: a claim after the signal fails and the port is never entered
   (the call ends `aborted`, its row is already terminal, nothing is
   stored); a claim before it means the tool started before the end was
   published, and it is cancelled cooperatively through that signal, as
   every aborted tool call in the harness is. That second case is the
   final boundary, the same one Pi has between a script's end and its
   settlement. A crash before the closing commit leaves no outcome and
   no ended children, and the rerun decides again.
5. **JSON equality is the keyed executor's.** Every comparison of
   arguments (a journaled global's, `earlier`'s) uses the equality
   `DurableNestedCalls.execute` applies to a key admitted before
   (`OwnedJson(a) == OwnedJson(b)`), so a check that passes is a
   reattachment that passes: no preflight may accept what the executor
   then refuses after other held calls launched. It is stricter than Pi's
   `sameJson` (object key order and `1` against `1.0` count), which a
   deterministic rerun does not show: the same start and results give the
   same JSON (a declared difference). A journaled global without `args` (its
   arguments were not durable JSON, DE35 decision 29) matches only a call
   whose arguments fail the same check (`_argument_refusal` is not
   `None`). `describe` spells a call `tools.<name>(<compact JSON>)` or
   `<name>(<compact JSON>)` with Python's `json.dumps(...,
   separators=(",", ":"), ensure_ascii=False)`; keyword arguments of a
   discovery global are a JSON object (DE35 decision 6). Each JSON is cut
   to 200 characters with `...` (DE37's details rows cut the same way),
   so a stored divergence or refusal text stays far below a
   `ToolExecutionResult`'s 65 536 characters whatever the arguments; Pi
   spells them whole (a declared difference).
6. **`earlier` reads every held key in one commit.** Pi awaits a snapshot
   and a task read per held call. The durable tool API has no snapshot or
   task read, so DE36a adds `admitted_call(tx, key)` to
   `durable/tool_nested.py` (the `NestedCallDoc` of `key` and its task's
   `input.call`, read only), which decision 2 needs for its key-first
   check; DE36b reuses it and checks all held calls in one
   `api.commit`, in call-id order, before any launch; the first mismatch
   diverges with Pi's text ("call <id> is <describe>, but was
   tools.<name>(<JSON>)"). One read sees one state, so no admission of
   this attempt can interleave with the check (it admits nothing before
   release anyway).
7. **Releasing a rerun.** After the gate: a replaying rerun releases at
   the acknowledgement of its last replayed result; a rerun without
   entries releases at its first run's acknowledgement (`seq` 0, after
   the `firstIssued` check); a first attempt releases at the gate (DE35b).
   Released calls still launch only once their count is committed
   (DE35b's gate).
8. **Ending too early.** Pi's `during` check after the run's outcome,
   verbatim, before `_complete`: a rerun whose `during.seq` is within the
   replayed part diverges when that result (or the first run) had been
   acknowledged by an earlier attempt, or a journaled entry after it has an
   id above `during.issued`.
9. **The fingerprint check on a rerun.** `_check_fingerprint` compares a
   recorded fingerprint with the run's and, on a difference, ends the call
   with Pi's text through decision 4 (a refusal before any delivery); a
   missing one is recorded as on a first attempt. Replay starts only after
   the check (the gate is the loop order: `_on_call` queues, delivery
   waits for `_gate_open`). Completion is gated too: today
   `_check_fingerprint` returns when `_stopped` is set, so a fast rerun
   could finish and store the guest's outcome before a scheduled check
   runs. Whenever the guest reported `started` (with its fingerprint),
   the fingerprint decision comes first after the run's outcome, before
   decision 8's end-too-early check and before `_complete`; a mismatch
   stores the refusal and the guest's outcome is dropped. The reported
   fingerprint must survive a terminal error: `deterministic.py`'s
   `_dispatch` drops a queued `_Started` event once the run has timed
   out or hit a sandbox error, so DE36a makes the run keep the reported
   fingerprint on its outcome (`ScriptOutcome.fingerprint`, host-side,
   set when `started` is read, whether or not its event is dispatched),
   and `_complete` checks that one when no check ran.
   **The run's limits are pinned too.** What a script sees from a stored
   result also depends on `ScriptLimits` (a reply over `reply_bytes`
   becomes a catchable `ToolError`; the output limits decide when a
   script fails), and neither the start nor the fingerprint holds them,
   so a changed configuration could turn a replayed success into an
   error without changing any count. DE36a pins the attempt's
   `ScriptLimits` in the start record's first commit, and every rerun
   runs with the pinned values, whatever the configuration says now. The
   time limit is pinned as the effective deadline: today the start stores
   a deadline only for an explicit `timeout_ms`, and without one the run
   takes the configured `wall_seconds`, so a rerun could get a fresh,
   another or no timeout. DE36a stores the effective deadline in every
   start: `startedAt` plus `timeout_ms` when given, else plus the
   configured `wall_seconds`, else (the default, `wall_seconds` is
   `None`) an explicit `null`, which pins "no time limit". A rerun's
   `wall_seconds` is the time left until a pinned deadline (DE35b's
   remaining-time rule, now for every start), or `None` for a pinned
   `null`, whatever is configured now. **Legacy starts are refused.** A
   start without the pinned `limits` field, or without the `deadline`
   field (a DE35b start with an explicit `timeout_ms` has a deadline but
   no limits), was written by a DE35b build (never released) and cannot
   show what its deliveries were
   computed under, and a smaller limit could turn a stored success into
   an error with the same call count. Its rerun is refused before any
   worker starts, as a module-version refusal is: the stored text is
   "The script cannot resume: it was started by an earlier code mode.",
   nothing is run or admitted, and the journal is untouched.
10. **A run ended from outside decides nothing only while the host goes
    away.** Pi stores nothing when someone other than the call closed the
    sandbox, but first waits until the call's own abort signal fires (the
    host is shutting down) and then throws as an interruption. A raise
    while the harness lives would be a tool failure with a terminal
    receipt (natively `_PinnedPort` turns it into an invocation failure
    and `_Tool.run` saves a failed receipt, so nothing could replay).
    Pipy's sandbox is one worker process per run; DE36c makes the run
    report a worker that ended by a signal the run did not send (a
    host-side flag on the outcome). The attempt then waits for the tool
    call's cancel event for a bounded grace (2 s): if it fires, the
    attempt stores nothing and raises as DE35 decision 28 (an interrupted
    call, replayed by the next attempt); if not, the host lives on and the
    worker's death is stored as the script's outcome ("Script sandbox
    failed: the worker ended by signal <n>"), so the call settles instead
    of hanging. A sandbox error with a regular exit (a memory trap, a
    protocol violation) stays the script's outcome: the same start and
    results give the same error.
11. **The narrowed interim (DE36a only).** A replaying rerun that reaches
    its release point ends with a stored error: "The script was
    interrupted by a restart and cannot resume past its journal yet. Run
    it again." A rerun without journal entries keeps DE35b's
    `INTERRUPTED` refusal without a worker. DE36b removes both.
12. **Out-of-order arrival, natively.** Native nested calls run in turn
    (DE35 decision 32), so two tool calls of one script do not overlap.
    The journal still orders results by arrival when a discovery global
    issued after a tool call is answered while the tool call runs: a
    script that submits `tools.hold` (id 1) and then calls `search_tools`
    (id 2) journals id 2 before id 1. DE36a's arrival-order case uses that
    shape; Pi's two-slow-tools case is the declared difference
    `nested-calls-in-turn` (DE35c).
13. **Restart stress.** DE36d runs, with the real guest on SQLite, scripts
    that mix sequential and submitted tool calls, discovery globals, clock
    and randomness reads, through repeated SIGKILLs of the host process at
    seeded points (each journal commit, each delivery, each admission,
    each count commit, the outcome's commit), rerunning until the call
    settles. Each run must end with the uninterrupted run's output, each
    key admitted once, each fixture tool run at most once per key unless
    it was running at the kill (then as its own replay policy says), and
    no admission before the rerun's barrier passed (checked from the
    stored trace and the tool runs). Memory has no reopen; its rerun is
    forced in-process through the cancel event (DE35 decision 28).
14. **Globals stay the discovery helpers (coordinator decision,
    2026-12-09: generic globals come only with DE38).** Pi's tests use internal
    globals with effects (`next`, `pick`, `forever`) through
    `options.globals`. Pipy's run has only the pure discovery helpers until
    DE38 adds the `models` globals, and adding a generic global would change
    the prelude and so the fingerprint. DE36 ports those cases with
    discovery globals where the case is about the journal (recorded
    outcomes, other arguments, another target) and with a held journal
    commit (the commit hook blocks) where Pi needs a global that does not
    finish; "drops a global's result after the script finished" needs an
    asynchronous global and waits for DE38. A global's `None` result is
    journaled as `{"ok": true, "value": null}` and replayed as `None`
    (Pi's `undefined` stays `undefined`).
15. **No pin raised; the fixture follows each slice.** DE36 changes
    neither the worker nor the prelude, so the fingerprint and DE35c's
    host-Python matrix stand (DE35 decision 33). Every DE36 slice changes
    files in `codemode-journal-v1`'s closure (`durable/codemode_journal.py`,
    `durable/tool_nested.py`, `codemode/deterministic.py`), and DE36a and
    DE36b change its expected cut outcomes (the interim error becomes the
    narrowed interim, then the resumed outcome), so each slice rewrites the
    fixture (DE35 decision 31) under one Python, rehashes its manifest and
    updates its declared differences in the same change: DE36a narrows
    `rerun-interim`, DE36b retires it.
    `CODEMODE_MODULE_VERSION` stays 1: replay changes nothing a script
    sees from stored results. `durable/scheduler.py` changes in one way
    (decision 4's signal to a running invocation whose row became
    terminal); `durable/session_core.py` is not changed. Every slice that
    changes a file a fixture manifest pins (the scheduler,
    `tool_execution.py` and `tool_nested.py` are in many closures,
    `tool-execution-v1` and `task-runtime-v1` among them) rehashes every
    such manifest in the same change.
16. **A settling codemode call finds its children ended.** Pi's
    invocation waits for its nested calls' admissions and its settlement
    aborts live children. Native `_Tool.run` awaits `nested.join()`, which
    waits for every call's whole run, before it saves the receipt.
    Decision 4 ends the children in the attempt's closing commit, so
    `join` (unchanged, for every tool) returns at once and settlement's
    `end_nested` (DE24c) finds nothing live. Ordinary tools keep DE25d's
    contract untouched: nothing ends their children before their own
    settlement. DE24/DE25d's nested tests are the guard.

## DE36a acceptance

`tests/durable/test_durable_codemode_replay.py`, against the real runtime
(skipped without `wasmtime` or the installed runtime), Memory and SQLite;
reruns on SQLite after a SIGKILL of the host process (the hook blocks
after the kill, as DE35b) and a reopen, on Memory through the cancel
event:

- **Replay without new effects.** A script with two sequential tool calls
  cut after the second result's journal commit before its delivery, and
  after its delivery before the outcome's commit: the rerun replays both
  results, runs no tool again (fixture tool run counts), admits no key,
  and stores the uninterrupted run's output. Clock and randomness read
  before and after a replayed result equal the first attempt's.
- **Order.** The arrival-order shape of decision 12: the rerun delivers id
  2 before id 1 with their recorded `at` values and the script's output
  equals the first attempt's.
- **Globals.** A journaled discovery global is answered from the journal,
  also after the start record was edited so the start would answer
  differently; `None` stays `None`.
- **The barrier.** A changed `issuedAfter` and a changed `firstIssued`
  diverge with Pi's texts; a journal entry whose id the rerun never
  issues before idling diverges ("waits without making call 99") without
  admitting anything; a removed `issuedAfter` is recorded again by the
  rerun's pump; a journaled global answered by a call with other
  arguments, or by a tool call, diverges.
- **The fingerprint.** A recorded fingerprint edited in storage ends the
  rerun with Pi's refusal before any delivery, also for a rerun whose
  script returns at once without any host call (its outcome is not
  stored), and for a rerun that times out (a tiny pinned remaining time)
  before its `_Started` event is dispatched: the mismatch refusal is
  stored, not the timeout; and for a rerun that both ends too early and
  reports another fingerprint: the fingerprint refusal is stored, not
  the divergence; a start without a
  fingerprint (SIGKILL before its commit, with a journal entry written
  into storage by the test) records it and replays.
- **Pinned limits.** A first attempt whose tool reply is just under
  `reply_bytes`, cut after the reply's journal commit, rerun with a
  configuration whose `reply_bytes` is below that reply: the rerun
  replays the reply as a success (pinned limits), and the output equals
  the uninterrupted run's. A script without `timeout_ms` under a
  configured `wall_seconds`, cut and rerun after the configuration
  changed (longer, shorter): the rerun times out at the first attempt's
  deadline, and a rerun after the deadline is DE35b's stored refusal. A
  script started without any time limit (`deadline: null`), rerun under
  a newly configured `wall_seconds`: the rerun has no time limit. Starts
  written into storage by the test with journal entries, one without
  `limits` and `deadline` and one with a DE35b `deadline` but no
  `limits`: both refused with the legacy text before any worker starts.
- **Deadline.** A rerun of a journaled script whose remaining time runs
  out during the replay ends as a timeout without admitting a call.
- **Interim.** A rerun that reaches release ends with decision 11's text
  and admits nothing; a rerun without entries keeps `INTERRUPTED`.
- **No admission without a key or after the stop.** A journaled call
  whose arguments the first attempt refused is answered with the refusal
  and admits nothing; a journaled tool entry whose key the test removed
  from storage diverges and admits nothing; a journaled call admitted
  with valid arguments whose replay passes an integer beyond 2^53 for the
  same id (the argument is `load("n") * (2**60 + 1)`, which `OwnedJson`
  refuses for `n` 1 and not for `n` 0, with `n` 0 in the first
  attempt's `start.store` and edited to 1 before the rerun) diverges with the
  key's text, delivers no refusal and admits nothing (decision 2).
- **A recorded refusal.** The refused entry carries the tool's name and
  its text; a rerun delivers that text even when the replay's arguments
  would be refused with another one; a rerun calling another tool with
  refused arguments at that id diverges; an entry without key and
  without `refusal` diverges.
- **The guest's finish.** With the real guest, a script that submits a
  tool call, awaits a discovery global (so the guest acknowledges and the
  launch gate opens) and returns, with the launch paused (test hook)
  after its `_stopped` check and before `execute` takes the lock, then
  resumed while the run's cleanup after accepting `done` is held (test
  hook, before the worker is killed and before `finished`): the stop was
  set when `done` was accepted, the launch admits nothing, and no child
  exists. The same with a script that times out instead of returning
  (cleanup after the timeout held): no child exists.
- **Stop against scheduling.** A launch paused (test hook) inside
  `execute` before it takes the lock, the stop set, then released: it
  admits nothing; paused after scheduling `_call`, the stop set: the
  closing commit waits for its admission and ends the child. A task that
  publishes its own successful outcome is not signalled by its
  publication (DE24/DE25d's and the scheduler's tests unchanged).
- **Closing after a held pump commit.** A divergence while the pump's
  journal commit is held (test hook): the closing commit waits and lands
  after it, and no journal entry is written after the stored outcome.
  The guard itself is tested directly: a journal change applied to a
  task whose `result` is stored changes nothing.
- **Reattachment errors.** An unexpected error from a reattachment with
  the session open settles the call with the stored error result of
  decision 4; the same error while the tool call's cancel event has fired
  stores nothing and the next attempt replays.
- **Children end with the attempt (decisions 4, 16).** A script that
  submits `hold` and returns: the outcome's commit ends the hold
  (`aborted`), its invocation is signalled and returns, the codemode
  call settles, and a following turn of the session runs. Two submitted
  tool calls, the first holding and the second admitted behind it, then
  a divergence: both end in the divergence's commit, and with the
  second's reservation held (test hook) until that commit is published,
  the second's tool is never invoked. A launch whose admission commit is
  held when the stop is set: the closing commit waits for it and ends
  the admitted child. A launch still before scheduling when the stop is
  set admits nothing. An unexpected error (`_fail`, test hook) while a
  `hold` runs: the error result and the hold's end are stored in one
  commit and the codemode call settles with that result; a SIGKILL
  before that commit (the hook blocks after the kill) leaves neither,
  and the reopen replays to the uninterrupted output; a closing commit
  that lands and then fails before its acknowledgement (test hook)
  leaves both, and the reopen returns the stored result; with the
  restart budget used up, the same reopen ends with the restart-limit
  error; a closing
  callback that raises (test hook in `end_nested`), and a closing
  commit whose assembly fails after `end_nested` returned (test hook),
  fail the session, nothing is stored, and the reopen replays; a conversation abort that
  wins while the closing commit waits for the line leaves the session
  open, and the call and its children settle aborted; a healthy close
  that seals the line while the closing commit waits (before the tool's
  cancel event fires) closes healthily, stores nothing, and the reopen
  replays without consuming restart budget for a failure. A closing
  callback and a reattachment whose work raises `TimeoutError`: the
  error reaches the attempt at once (the session fails for the closing
  commit; the reattachment's error is stored as decision 4's error
  result), not a cancellation after the signal. An error whose
  message holds a lone surrogate and a private marker: the stored text is
  the fixed one, without either. A child held
  (test hook) in `_transport` until the closing commit is published
  never invokes its tool; one held after the hand-off, before the worker
  claims the port, never enters it; and a worker held right after a
  failed or successful claim (test hook) shows the ordering: a failed
  claim never enters, and after a successful one the port's
  `ToolContext.cancel_event` is already set when the closing commit's
  publication returns, before the worker resumes (a `write` entered then
  sees the cancellation before it writes). A SIGKILL before
  the closing commit leaves neither outcome nor ended children. An
  ordinary tool that cancels its wait right after admitting a slow child
  still settles only after the child finished its work (DE25d).
  DE24/DE25d's nested and scheduler tests pass unchanged, and every
  manifest that pins the scheduler is rehashed (decision 15).
- **Fixture.** `codemode-journal-v1` rewritten and rehashed, its
  `rerun-interim` difference narrowed (decision 15).
- **Stored state.** After each rerun the journal still equals the issue
  trace (recorded counts filled in, nothing appended for replayed
  entries), the outcome is stored once, and the documents retire with the
  task.

Without the change the test file fails: every rerun returns
`INTERRUPTED`.

## DE36b acceptance

Same file and harness:

- **Pi's restart case.** `echo a`, then `hold` (cut while `hold` runs: it
  was admitted under `c2` and not journaled), then `echo b`: the rerun
  replays `echo a`, releases, launches `hold` with key `c2` (reattached,
  not admitted again), goes live for `echo b`; `echo` ran once per text;
  the output equals the uninterrupted run's.
- **A rerun without journal entries.** Cut after the first run's count
  commit with two calls admitted: the rerun releases at its `seq` 0
  acknowledgement and reattaches both keys; a rerun whose first run makes
  one call fewer diverges at the count ("its first run made 1 calls,
  where it had made 2") without launching; a rerun whose call 1 now has
  other arguments (edited `start.store`) diverges at release with Pi's
  text and the earlier `echo` ran once.
- **Live after replay.** A count the live run never recorded is recorded
  once the replay acknowledges it, and the call then continues live and
  finishes after a second restart.
- **SIGKILL cuts.** After an admission before its result's journal
  commit, after a journal commit before its delivery, after a delivery
  before the next count commit (DE35b's three cuts, now resumed): each
  rerun completes with the uninterrupted output, each tool once per key.
- **No interim.** `INTERRUPTED` and decision 11's text are gone (a grep
  test), DE35b's tests that expected them now expect the resumed outcome;
  `codemode-journal-v1`'s cuts expect the resumed outcome and its
  `rerun-interim` difference is retired (decision 15).
- **One equality.** A held call whose arguments differ from the admitted
  key's only in object key order, and one with `1.0` for `1`, diverge at
  release; when the mismatch is in the second of two held calls, neither
  launches (no task admitted, the first's tool not run).

Without the change the restart case ends with the interim error.

## DE36c acceptance

`tests/durable/test_durable_codemode_divergence.py`, same harness:

- Every divergence case of the "Pi's cases by slice" table marked DE36c,
  in Python, with Pi's text in the stored result, no tool admitted after
  the divergence (key counts before and after), and the run's own outcome
  never stored.
- **After the end.** A script that makes a call and ends while that
  call waits for its count commit: the call is never launched. A call
  launched before the end whose admission commit is held (test hook)
  until after the run finished: it is admitted, ended `aborted` in the
  closing commit, and with its reservation held until that commit is
  published its tool is never invoked.
- **Large arguments.** A divergence at a call whose arguments are
  100 000 characters of JSON: the stored text holds the 200-character
  cut and the call settles with the divergence, not an invocation
  failure.
- **Ending too early.** Pi's three cases (within the journal, without a
  recorded count, a rerun without entries ending in its first run).
- **A run ended from outside.** The worker alone is SIGKILLed while the
  script waits on a held tool and the session closes within the grace:
  the codemode task is checked before the reopen (not terminal, no
  receipt, no `result`), and the reopen replays and finishes with the
  uninterrupted output. The same kill with the session left open: the
  call settles with the sandbox failure stored once.
- **Cleanup.** Pi's case: a call still running when the script ends
  (`tools.hold` never awaited) is ended in the outcome's commit
  (its task terminal, `aborted`, its tool ran once), the codemode call
  does settle (decision 16); a call an earlier attempt admitted that the
  rerun never made again (diverged rerun) is ended in the divergence's
  commit; a call the script made before ending but not yet launched is
  never launched (decision 4). DE24/DE25d's nested-call tests pass
  unchanged.
- **Module version on a rerun with a journal.** A start with another
  version is refused before any worker starts, journal untouched.

## DE36d acceptance

`tests/durable/test_codemode_replay_stress.py` and
`tests/durable/test_codemode_replay_fixture.py` with
`tests/fixtures/durable/codemode-replay-v1.expected.json` and its
manifest, as DE35c's fixture (DE35 decisions 30 and 31):

- **Stress.** Decision 13 over at least three scripts and 30 seeded cut
  points each on SQLite, and the in-process rerun on Memory; the seed is
  printed so a failure reproduces.
- **The fixture.** Rerun traces on Memory and SQLite equal to one fixture
  value each: `replay-sequential`, `replay-arrival-order`,
  `replay-globals`, `rerun-without-journal`, `count-recorded-on-replay`,
  and one per divergence text (count, first run, waits without call,
  global arguments, target, admitted key, fingerprint, ended too early).
  Each pins the found journal, the rerun's calls, idles, deliveries,
  launches, the nested keys and tool runs, the stored journal and outcome.
- **Declared differences.** `codemode-journal-v1`'s, as DE36a and DE36b
  left them (`rerun-interim` retired); added: globals without effects
  until DE38 (decision 14), a run ended from outside (decision 10), one
  read for `earlier` (decision 6), the executor's stricter JSON equality
  (decision 5). Each with its Pi source, Pi's behaviour, pipy's and its
  owner. Later slices that change the closure (DE37) rewrite this
  fixture too.
- **Docs.** The "Durable codemode recovery" section becomes the codemode
  recovery guide: what a rerun does, what diverges and what the model
  sees, what is never rerun, the declared limits of determinism (DE35
  decision 8), what an operator does after a divergence (run the script
  again).
- P36 and P37 rows: branch evidence with the fixture and the stress
  test; they close with the delivered revision's `just test-full` and
  the pinned chain.

Without the change the fixture and its manifest do not exist.

## Expected declared differences to Pi

| Difference | Pi | Pipy | Owner |
| --- | --- | --- | --- |
| Arrival order of two tool calls | Parallel nested calls can finish in any order | Native nested calls run in turn; arrival order is shown with a tool and a global | DE35c (`nested-calls-in-turn`), DE26 |
| Globals with effects in tests | `options.globals` (`next`, `pick`, `forever`) | Discovery helpers only; a held journal commit stands in for a global that never finishes | DE38 |
| A sandbox closed by the host | The controller tells it apart and waits for the call's abort | A worker ended by a foreign signal waits a bounded grace for the call's cancel event, else it is the script's sandbox failure (decision 10) | DE36c |
| Argument equality | `sameJson`: key order ignored, one number type | The keyed executor's `OwnedJson` equality (decision 5) | DE36a |
| `earlier` | One snapshot and task read per held call | One read commit for all held calls | DE36b |
| Local refusal in the journal | No tool call is refused locally | A locally refused tool call is journaled with its `refusal` text; an entry without key and refusal diverges (decision 2) | DE36a |
| Abort of live children | Aborted at settlement | Ended by `end_nested` in the attempt's closing commit, after its admissions passed (decision 4) | DE36a |
| Script limits | Fixed by the code | Pinned in the start record; a rerun uses them (decision 9) | DE36a |
| Argument previews in messages | `describe` spells arguments whole | Cut to 200 characters (decision 5) | DE36a |
| `describe` spelling | JavaScript call syntax, spread arguments | Python names, keyword arguments as one JSON object | DE35 decision 6 |

## Recorded decisions

- **DE36a is split into DE36a1 and DE36a2** (DE36a1 worker, 2026-12-09).
  DE36a did not fit one run. DE36a1 lands the replay (everything a rerun
  needs to answer its journal, check it and diverge) and leaves decision
  4's stop fence and closing commit, decision 16 and their acceptance
  bullets to DE36a2. The cut is coherent: a DE36a1 rerun admits no nested
  call (release ends with the narrowed interim), and it reattaches only to
  keys whose journal entry proves their child finished (an entry is
  written after the nested result returned), so it creates no live child;
  the gap DE36a2 closes (live children holding `join`, a launch racing the
  run's end) exists on main for first attempts already and is unchanged.
- **DE36a1 decisions** (worker, 2026-12-09), each where the spec left it
  open:
  - *Refusal order.* Version, then a start without pinned `limits` or
    `deadline` (also one whose `limits` do not hold exactly the pinned
    fields or fail `ScriptLimits`' checks: it cannot show what its
    deliveries were computed under), then the passed deadline, then the
    rerun without entries. All before any worker.
  - *Deadline from `wall_seconds`.* Rounded up to whole milliseconds
    (`startedAt + ceil(wall_seconds * 1000)`): the start holds integers,
    and a deadline never ends a run before the configured time.
  - *A rerun's events wait for the gate.* On a rerun, calls and idles the
    run reports before the fingerprint check passed are kept in order and
    handled once it passed, so the fingerprint decision comes before any
    barrier or replay divergence (decision 9). Pi checks counts at once;
    the order only matters when both differ, and then the fingerprint
    refusal is the one stored. First attempts are unchanged (DE35b).
  - *The interim records the replay's counts first.* When the replay
    reaches the end of its journal, the pump commits the acknowledged
    counts and the narrowed interim is decided after that commit, so a
    count the first attempt never recorded is stored (decision 3) before
    the call ends.
  - *The fingerprint at completion.* `_complete` compares the run's
    reported fingerprint only when a fingerprint was recorded and no check
    ran; a first attempt (or a rerun without a recorded fingerprint) whose
    run ended before its check stores its outcome without recording one,
    as DE35b did. A worker that never reported a fingerprint before a
    timeout stores the timeout: nothing was delivered.
  - *A key whose task is not this call's nested call* (storage edited by
    hand) diverges with "..., but was another call".
  - *Previews.* A lone surrogate in a preview becomes `?`: the stored text
    must be durable JSON.
  - *The in-process rerun.* Memory and SQLite reruns run in one tool
    invocation: a test port runs a first attempt that a test hook cuts
    (it fails as a stopped call does and stores nothing), lets the test
    edit storage, then runs the rerun on the same task, documents and
    keys (`tests/durable/test_durable_codemode_replay.py`). SQLite reruns
    after a SIGKILL and a reopen are in `test_durable_codemode_tool.py`
    (a cut after the last journal commit replays to the outcome; the
    earlier cuts end with the narrowed interim or, without entries, the
    interim refusal) and in the rewritten `codemode-journal-v1` cuts.
  - *Idles heard after the run ended* (review round 1). The run reads the
    next replayed result before the attempt hears of the idle that
    allowed it, so a script can end before its idles are handled. A rerun
    therefore checks every idle its run reported, also after the run
    ended, and decides a divergence before the run's outcome is stored;
    the counts a replay acknowledged are stored before that outcome.
    Delivering ahead of the check stays (no replayed delivery has an
    effect, and nothing is released before the barrier passed).
    A run that times out or fails drops the idle events it has not
    dispatched yet, so the run also keeps every validated idle on its
    outcome (`ScriptOutcome.idles`, host-side, as `fingerprint`), and the
    rerun checks those too before it stores the timeout or failure
    (review round 2).
    The counts a replay acknowledged are stored before the narrowed
    interim too, also when the run ended first (review round 3).
    One rule replaces these cases (review round 4, simplified): every call
    and idle the run reported reaches the same handlers once, also after
    the run ended: those it dispatched through its callbacks, and those a
    terminal error kept it from dispatching through its outcome
    (`ScriptOutcome.idles`, every idle, and `ScriptOutcome.issued`, only
    the calls never dispatched, so the host keeps no argument it already
    handed on; review round 5). Journaled calls are still checked (the key
    read included), counts checked and recorded, and a replay that passed
    its journal still ends with the narrowed interim; only deliveries and
    new reattachments stop with the run. A reattachment under way when
    the run ends is not cut short by the attempt's own stop: it waits only
    on the host's stop (a journaled key's call has finished or is held, so
    the answer comes at once), and its refusal always diverges (review
    round 5). The two polling waits (`_waited`, the tool API's `_run`)
    pass a work-raised `TimeoutError` as decision 4 says: a reattachment
    that waits on the host's stop would otherwise spin on it (review round
    6), so that part of decision 4 moved from DE36a2 into DE36a1.
  - *No key read for a journaled refusal* (review round 7). An entry
    with `refusal` is journaled only when the attempt refused the call
    itself and admitted nothing, so its replay reads no key.
  - *The key read creates nothing* (review round 8). `admitted_call`
    reads the `c<id>` document through `TaskTx.peek_doc`, a read-only
    lookup that returns `None` for an absent or retired address instead
    of acquiring (and so creating) it; a missing key diverges and stays
    absent. A small addition to `durable/tx.py` and the scheduler's task
    transaction; Pi's `earlier` only reads too.
  - *The key names its own call* (review rounds 8 to 11). One check in
    `durable/tool_nested.py` serves the key read, the admission (and so
    the reattachment) and the read after waiting for settlement: the key
    document must be an object whose `taskId` is a positive safe integer
    naming a nested `pi.tool` call of this task (the scheduler's
    `nested_child`) whose input passes `nested_tool_input` and records the
    same key and the call id `<caller's call id>/<key>` (the attempt gets
    its caller's id as `CodemodeCallSetup.call_id`); a stored result must
    be exactly `nested_result` of that task, its output readable and made
    for that call id and tool. Anything else (a sibling with the same tool
    and arguments, another caller's call, another task, a malformed
    document or result) is no admitted call: the replay diverges instead
    of replaying another call's result or raising.
  - *Reattachment never schedules* (review rounds 11 and 13). A
    reattached key without a stored result answers from its child's row:
    ended (the fallback text) or held (the held text); a child still to
    run, or a completed one whose outcome records the `nested` result
    marker (settlement stores the result in the same commit), is refused,
    so an inconsistent journal cannot run a tool before the replay caught
    up. Conversely a stored result answers only beside a terminal child
    whose outcome records that marker (review round 14); one rule,
    `_answer`, serves the key read, the admission and the read after a
    wait. The key read (`admitted_call`) already applies it, so a guest
    that finishes before the reattachment still diverges. An ordinary keyed call (`reattach=False`) still
    starts the drain of the child it admits or finds and waits for it, as
    before; only the replay's reattachment never does.
  - *Reattachment never admits* (review round 1). Besides the key read,
    the replay calls `DurableNestedCalls.execute(..., reattach=True)`,
    which refuses in the admission's own commit when the key was never
    made, so a key that disappeared between the two commits diverges
    instead of admitting a child. A fourth bounded change to
    `durable/tool_nested.py` next to the overlap table's three.
  - *Limits the start can hold* (review round 1). An integer limit above
    2^53 - 1 is pinned as 2^53 - 1 (no run can tell them apart) and every
    attempt, the first included, runs with the pinned values; numeric
    subclasses are stored as plain numbers. A rebuilt time limit never
    passes the CPU ceiling `ScriptLimits` allows; where a pinned margin
    leaves no room for the time left, the time left wins and the margin
    takes the rest, staying positive (it only sets the guest's backstop;
    review rounds 2 and 3).
  - *Left to DE36c.* The fingerprint case "a rerun that both ends too
    early and reports another fingerprint" needs decision 8's check; the
    order (fingerprint before the end-too-early check, before
    `_complete`) is already DE36a1's.
- **DE36a2 decisions** (worker, 2026-12-09), each where the spec left it
  open:
  - *Tests in a file of their own.* DE36a2's acceptance is
    `tests/durable/test_durable_codemode_closing.py`;
    `test_durable_codemode_replay.py` (DE36a1's) was already near 1 900
    lines. Its in-process rerun harness gained an optional third attempt
    (a rerun with a cancel event of its own), and its cut now fires the
    first attempt's cancel event before `_fail`, since a failure with the
    host alive is now a stored outcome.
  - *`TaskSignal` moved out of the scheduler* into
    `durable/task_signal.py` (re-exported by `durable/scheduler.py`), so
    the claim does not grow the scheduler under its line guard. The
    scheduler's one change stays in `_observe`; the signal itself is set
    in `run_slots.fence`, under the scheduler's guard, before the
    publication returns.
  - *"Ended by another task's commit"* is a published row that is terminal
    and carries the abort mark: every settlement by another commit
    (`end_nested`, an abort handler) sets the mark, and a task's own
    completion does not. A run an earlier mark fenced is signalled again
    by the terminal publication (review round 1): the earlier one only
    queued its signal for the phase host.
  - *The claim is in `_PinnedPort.invoke`*, the last step before a tool's
    own code on its worker; a failed claim is an invocation failure that
    `_transport` turns into `ProgressEnded` (the signal is set), so nothing
    is stored for the ended child.
  - *The admission report* is a callback, `execute(..., admitted=...)`,
    called once: after the admission's commit landed or failed, or when
    `execute` returned or raised before scheduling one; also when the
    launch's worker thread never runs `execute` (review round 1).
  - *A pump commit that lands after the stop* delivers nothing to the
    guest and launches nothing; the closing commit waits for it. A failed
    count commit after a rerun's run ended is decided as an unexpected
    error, as in `_past_journal` (review round 1).
  - *Every decided outcome is a closing commit*, the refusals before the
    worker included (they also end live children an earlier attempt left).
    Once an outcome is decided, a later `_fail` is ignored: the closing
    commit reports its own failure. `_fail` cancels the run with a fixed
    reason, never the exception's text.
  - *The closing commit's cancellations* are `InvocationEnded`,
    `ToolApiCancelled` and `SessionClosedError` (a healthy close); each
    raises `CodemodeCallCancelled` and stores nothing. Every other error
    calls the session's `fail(error)` (`CodemodeCallSetup.fail`) and is
    raised.
  - *Test seams*: `tool_nested._execute_seam` (before the admission lock,
    after scheduling), `deterministic._after_finish` (after `on_finished`,
    before the worker is killed), `tool_execution._port_seam` (before and
    after the claim) and `_transport_seam` (before the environment).
  - *The abort case* marks the codemode caller, as DE25d's "a caller
    marked during a nested call" does; the test host refuses a
    conversation abort of a generation root. The marked model-issued
    caller then stays held until its generation's abort closes the round
    (DE25d), its child ends `aborted` and nothing is stored.
  - *The second child's reservation* is held by the first child's run:
    the owned drain runs a caller's nested calls in turn, so the second is
    reserved only after the hold ended, and its row is terminal by then.
    No reservation hook was added.
  - *An ordinary tool that cancels its wait* stays DE25d's
    `test_a_cancelled_wait_leaves_the_call_running_and_its_key_returns_its_result`,
    unchanged.
- **DE36b decisions** (worker, 2026-12-09), each where the spec left it
  open:
  - *Tests in a file of their own.* DE36b's acceptance is
    `tests/durable/test_durable_codemode_release.py`, on the in-process
    rerun harness of `test_durable_codemode_replay.py` (near 1 900 lines)
    with a fixture tool `gate` that runs until the test opens it or its
    call is cancelled; SQLite reruns after a SIGKILL and a reopen stay in
    `test_durable_codemode_tool.py`, which gains the cut after an
    admission before its result's journal commit, and in the rewritten
    `codemode-journal-v1` cuts (still four).
  - *The release reads identity only.* `admitted_call(tx, key, call_id,
    settled=False)` skips the replay's rule that a key must answer at
    once (`_answer`): a held call's key may name a call still running
    (Pi's restart case: `hold` admitted and running at the cut), which
    the replay's key read refuses. Whether the key can answer is then the
    launch's `execute`, as for every keyed call. A keyword parameter of
    DE36a's read, no new function in `durable/tool_nested.py`.
  - *A key that does not hold this call's nested call* (storage edited by
    hand) diverges at release with "..., but was another call", as on
    replay (DE36a1's decision); Pi's `earlier` lets a non-nested input
    pass. One rule for both reads.
  - *A key refusal at a launch diverges* (Pi `launch`): a
    `NestedCallRefused` from a launched call stores "call <id> is
    <describe>: <message>" instead of decision 4's fixed error, so it stays
    uncatchable for the script and names the call.
  - *Calls made while the read runs* are new (every recorded count
    matched before the release began) and are released unchecked after
    the checked ones, as Pi's `release` does.
  - *A failed read* ends the call through `_fail` (Pi `fail`). A release
    that would start, or a read that returns, after the run ended does
    nothing (Pi `stopped`); the held calls of a run that ended are
    DE36c's (the end-too-early check, cleanup). The release's task checks
    the stop again before it reads, and a read that fails after the stop
    fails nothing, so it never replaces the run's own outcome (review
    round 1).
  - *Test seam:* `_observe("admission", id)` once a launched call passed
    its admission (decision 4 (c)'s report), on the attempt's loop.
  - *The declared difference "one read for `earlier`"* goes into the
    fixture manifest with DE36d (its acceptance lists it); DE36b only
    retires `rerun-interim`.
- **DE36c decisions** (worker, 2026-12-09), each where the spec left it
  open:
  - *Tests in a file of their own.* DE36c's acceptance is
    `tests/durable/test_durable_codemode_divergence.py`: the divergence
    and end-too-early cases on `test_durable_codemode_replay.py`'s
    in-process rerun harness (with DE36b's `gate`), the cleanup, after-end
    and sandbox cases on `test_durable_codemode_closing.py`'s production
    tool, the reopen on SQLite. Cases DE36a and DE36b already enforce in
    code (a diverging replay admits nothing new, a held global checked
    against a tool key, every held call checked before any launch, large
    arguments, the module version) are pinned there without a code change.
  - *Where the end-too-early check runs.* In `_rerun_ended`, after the
    fingerprint (decision 9) and after every call and idle the run reported
    went through the barrier, so a count or replay divergence the run
    reported first is the one stored; before the acknowledged counts are
    committed, so a divergence stores no count (Pi diverges before its next
    pump). The text keeps Pi's number for the first run: "it ended after
    result 0, where it went on before". "A journaled entry after it" is
    read as the entries after position `during.seq`; the entries before it
    were delivered, so their ids never exceed `during.issued`.
  - *How the run tells a foreign end apart* (decision 10). The run
    signals its worker only after its I/O loop (`_Worker.kill` in
    `_Channel._run`, the reap in `_cleanup`) and sets no rlimit. So when
    that loop ends with a sandbox error and no exit report, however it
    noticed the death first (every pipe at its end, a failed write of a
    result or of its clock; review round 1), and the worker ended by a
    signal, someone else ended it (a kill, or its own crash, which the
    spec's "a signal the run did not send" includes). The run's own ends
    (its stop, a timeout) and a script's own error are never looked at. The
    run looks with `waitid(P_PID, pid, WEXITED | WNOHANG | WNOWAIT)` for up
    to 1 s (the pipes close before the process can be waited for; a live
    worker's sandbox error, such as a protocol violation, waits that long)
    and never reaps there, so its process group is still signalled only
    while unreaped. `os.waitid` where Python has it; macOS before Python
    3.13 lacks it, so libc's `waitid` through `ctypes` there (review round
    1; `durable/ownership.py` reads macOS's `statfs` the same way). The
    error is the sandbox error "the worker ended by signal <n>" and the
    host-side flag `ScriptOutcome.killed_by`.
  - *The grace* (`_FOREIGN_END_GRACE_SECONDS`, 2 s) is waited after the
    attempt's own decisions (a divergence already stored stays) and before
    the rerun's checks and the run's outcome; a cancel event that fires
    within it raises `CodemodeCallCancelled`, as a cancel that fired during
    the run does. The attempt reports `foreign end` (the signal) to its
    test seam when the grace starts.
  - *The end of a launch whose admission is held* uses DE36a2's
    `_transport_seam` for "its reservation held": the owned drain reserves
    and dispatches the child right after its admission, so the hold is
    placed before its environment, as DE36a2's case does.
- **DE36d decisions** (worker, 2026-12-10), each where the spec left it
  open:
  - *The stress clock.* Decision 13 compares every run with the
    uninterrupted output, but a live result after a restart gets the
    restart's clock value, so the stress pins the call's clock: the start
    reads `STARTED_AT` and a result's `at` is `STARTED_AT + 1000 * id`
    (the test replaces the attempt's `_Finished` constructor). A result
    then has the same clock value whichever attempt made it, and the
    scripts read the clock only where the last delivered result is fixed
    (after a sequential call), since the arrival order of submitted calls
    and a global may differ between runs.
  - *Seeded kill points.* A kill point names a step by what it did:
    `("admission", n)` and `("delivered", n)` by occurrence, `("entry",
    id)` for the journal commit that first holds call `id`'s result,
    `("count", k)` for the one that first holds the count after result `k`
    (`k` 0: `firstIssued`), and `("result", 1)` for the outcome's commit.
    Submitted calls can share a journal commit between results and counts
    that arrive together, so counting journal commits gave no stable
    schedule (review rounds 1 to 5); named by content, every result and
    every count commit of every script is a point whatever the batching
    (simplified in round 5 instead of bounding the batching). Each
    script's schedule lists every point its uninterrupted run passes (13,
    16 and 23 points), checked against the reference run, so a seed names
    the same point on every run. Seed `n`'s first attempt dies exactly at
    the `(n mod E)`-th of the `E` points (from 0), so 30 seeds cover every
    point of each script; each later attempt dies again with probability
    one in three at a point the seed's generator picks, the fourth never,
    and none once the outcome is stored (the reopen returns it and passes
    no point; review round 2), so some seeds are killed two or three
    times. A rerun passes only what is new to it (it admits only the calls
    it launches, a held call that reattaches to an earlier key included,
    journals only new results and counts, and delivers the replayed
    results again), so a point it does not pass is cut at the outcome's
    commit, and its trace must show it never passed it: every scheduled
    kill happens.
  - *"Running at the kill"* is a nested child whose row is not terminal
    after the kill and whose tool run started in the killed attempt; each
    such kill allows that value one more run (`echo` is replay-safe). Every
    other value runs exactly once over all attempts.
  - *The barrier from the trace.* Each attempt writes its `_observe`
    events to a file before an event can be its kill point; a rerun (a
    stored start without `result`) must show no `launch` or `admission`
    before an `idle` whose `seq` reaches the number of journal entries it
    found, and the tool log must show no run, during that attempt, of a
    call the found journal answered.
  - *Memory.* Six seeded in-process cuts per script at any point of the
    schedule but the outcome's commit (after it an attempt returns its
    stored outcome), on DE36a's in-process rerun harness; the host closing
    ends no child there, so every tool runs exactly once.
  - *The fixture's scenarios* use the in-process harness on both backends
    (one value each). "Target" is the journaled-entry case (a global where
    the journal has a tool call: "..., but was a tool call"), "first run"
    an edited `firstIssued`, "ended too early" the within-journal case,
    "admitted key" DE36b's release case, and "rerun without journal" one
    admitted, running `gate` call followed by a live `echo` (two submitted
    calls may pass their admissions in either order, review round 1);
    "arrival order" submits a `gate` call, calls `search_tools` and opens
    the gate once the count after the global's result is committed, so the
    journal holds the global with its count, then the gate, on every run
    (a fixed delay left that to timing, review round 7); a rerun's `fingerprint` event
    exists only when the check passed, so the fingerprint scenario's
    expected text names the first attempt's fingerprint. A cut that counts
    what it saw (`admitted_both`) is built per run.
  - *The closure* pins every test module the fixture's values come from:
    the fixture and stress tests and every module under `tests` they
    import, directly or through another (the in-process harness, the
    hosts and tools, the early-end script, the masking, the generation
    support); a test lets Python itself decide that set as far as
    module-level imports go: a fresh interpreter on the `sys.path` pytest
    set up, in the environment the modules were collected in (before an
    autouse fixture changes it), imports the two modules, and the files
    under `tests` it loaded, plus the inputs pinned by hand, must equal
    the closure. Imports inside functions are not followed: the one test
    input only a function loads (`tool_support.py`, imported inside a
    `test_tool_boundaries` test) is pinned by hand. Rounds 7 to 17 grew a
    scan that also repeated function-level imports, and each round found
    another rule Python has for them; round 18 cut the scan back to
    module-level imports (decision: the drift guard is a test aid, not
    an operating path, so a smaller guard with stated limits beats an
    ever-growing one).
  - *Limits of the closure guard* (documented, not fixed; none affects a
    run, only how early a changed test helper is noticed):
    - A test helper imported only inside a function is not found by the
      scan; a new one must be added to `BY_HAND` and the closure by hand.
    - An import whose branch depends on the environment or on `sys.path`
      changes made at test time is seen as at collection only.
    - Namespace-package shadowing, star imports that load submodules and
      guarded optional imports are seen exactly as Python resolves them
      at collection; anything a test loads later is outside the scan.
  - *The pinned comparison.* The guest is Python, so no Pi run is
    compared (DE35 decision 30); the manifest pins the four Pi sources at
    the reference commit, each scenario names its Pi case, and with
    `PIPY_PI_SOURCE` the test checks the sources' hashes and that every
    named case is in the pinned `codemode.test.ts`. The durable tool's
    pinned comparison stays DE38c's.
  - *Declared differences.* `codemode-journal-v1`'s twelve carry over word
    for word (a test pins it), except `nested-calls-in-turn`'s native
    text, which points at the arrival-order scenario. `declared-limits`
    now says, in both manifests, in [Python codemode](../codemode.md) and
    in DE35's decision 8, that the barrier ends a rerun only where an
    unsupported input changes what it checks; otherwise the rerun goes on
    and its output may differ (review rounds 7 to 9); added are the
    four the acceptance lists (globals without effects, a sandbox ended
    from outside, one read for `earlier` as DE36b left it, JSON equality)
    and the other five of "Expected declared differences to Pi" (the
    journaled local refusal, children ended in the closing commit, pinned
    limits, argument previews, the `describe` spelling): 21 in all.
  - *P36 and P37.* Their evidence ledger rows name the DE36d evidence and
    stay `OPEN`, as `coverage.json` keeps them (source-only, as DE35c and
    DE33g/DE32b7 left theirs): they close with the delivered revision's
    `just test-full` and the pinned chain, which is the coordinator's.
  - *No product change.* The stress and the fixture found no defect, so
    DE36d changes tests, fixtures and docs only; `scheduler.py` and
    `session_core.py` are untouched.
- **Generic globals only with DE38** (coordinator, 2026-12-09). Pi's
  internal `options.globals` are not added to the prelude in DE36; that
  would change the fingerprint and rerun DE35c's matrix for test-only
  globals. DE38a's generic global support adds Pi's three global cases
  (decision 14).

## Open questions for the owner

None.
