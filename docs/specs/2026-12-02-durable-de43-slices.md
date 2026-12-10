# DE43 — ordinary JSON/RPC and synchronous SDK on the durable store

Target: Pi durable `v1.5.0` (`f9a26365568127461c47a07a37dcb42c140a3ac5`),
`packages/durable/src/harness/*` (`harness.commit`, `Conversation.submit`,
`HarnessOptions.readOnly`) and bridge row U56. Plan row
[DE43 / DE42](2026-10-19-durable-execution-plan.md#milestone-d-native-adoption-migration-and-final-parity-gate),
parity rows P41 and P42, which stay OPEN until DE45 closes them. Order 8 of
the [TUI path](2026-12-01-durable-tui-path.md#separately-deliverable-work):
DE43 passes the same store between JSON/RPC, the synchronous SDK, the viewer
and the TUI.

## Where the modes stand

Paths are relative to `src/pipy_harness/`.

| Mode | Today | Store |
| --- | --- | --- |
| Ordinary RPC (`pipy repl --mode rpc`) | `native/automation/rpc.py` over the coding session controller, volatile queue and settings owner | JSONL session tree |
| Ordinary synchronous SDK | `product_api.py` (`create_product_session`, `open_product_session`) over the same coding lifetime | JSONL session tree |
| Async durable SDK and headless CLI | `durable_product_api.py`, `durable_cli.py` | durable SQLite store |
| Durable TUI (DE42) | `durable_tui.py`: a private loop thread owns the async product session | durable SQLite store |
| Synchronous durable SDK (DE43a) | `durable_sync_api.py`: the async product session on a private loop thread | durable SQLite store |

## Rules for every DE43 slice

- **One authority.** Every mode opens the store through
  `create_durable_product_session` / `open_durable_product_session`. They
  check the DE41 routing record, take the SQLite `PathOwner` lease and own
  the one Session line. No mode mirrors into a JSONL tree, keeps its own
  queue or caches an answer it has not read from a commit.
- **Handover is close and open.** One process writes a store at a time. A
  mode hands over by closing (which releases the lease) or by dying; the
  next mode opens the exact path and resumes what is unfinished once, as the
  TUI does. A second concurrent writer is refused by the lease, never
  merged. The read-only viewer (DE43d) is the only concurrent reader.
- **Opt-in.** `pipy repl --mode rpc`, `create_product_session` and
  `open_product_session` keep the JSONL tree and their behaviour until
  DE44. The ordinary automation comparison gate stays green in every slice.
- **Same refusal codes.** A mode reports `DurableProductError` codes
  unchanged (RPC as the `error` string of a failed response); it never
  invents a success for a capability the durable owner lacks.
- **Product stores are SQLite.** The factories take a path; Memory is
  exercised below the product layer only.

## Work orders

| Slice | Scope | Depends on | Status |
| --- | --- | --- | --- |
| DE43a | Synchronous durable SDK: `create_durable_sync_session`, `open_durable_sync_session`, `DurableSyncSession` with blocking `submit`, `submit_continue`, `resume`, `authorize_retry`, `adjudicate_interrupted`, `submission_status`, `wait_submission`, `inspect`, `completed` and `close`. | DE11–DE19 product surface only | Implemented |
| DE43b | `pipy durable rpc --store … --workspace …`: ordinary RPC framing and idle commands over one store. | DE43a loop owner; committed event projection | Implemented |
| DE43c | Busy controls through RPC and both SDKs: `steer`, `follow_up`, `abort`, `abort_retry`, config while running. | Busy product admission over the DE19 inbox; public conversation abort (DE16l); DE25 round abort | Explicit inputs in DE43c2, ordinary inputs in DE43c3, abort in DE43c4, configuration in DE43c5 (implemented; retry abort stays refused `incompatible`) |
| DE43c5 | Durable configuration while running and idle: `configure` on both SDKs and the RPC model, thinking, queue-mode, auto-compaction and auto-retry commands. | DE43c4; product settings document; header selection binding | Implemented (model change idle only; see its limits) |
| DE43d | Read-only viewer (U56) for SDK, RPC and TUI. | Owner decision below (coordinator: A) | Implemented (SDK viewer; RPC and TUI modes in DE43d2) |
| DE43e | Public host-commit API (Pi `harness.commit`) on the async and sync SDK. | DE18d shared admission | Implemented |
| DE43f | Tool output across modes: `bash` and nested output, tool progress, subagent calls in RPC events and the SDK view. | DE24 nested output, DE25 scheduler, DE26 tool progress, DE31 subagents | Implemented (RPC `bash` record and committed tool output in DE43f; progress, nested and subagent calls in DE43f2) |
| DE43g | Cross-mode process acceptance (below) and SDK/RPC docs closeout. | DE43a–c, DE42 step 5 | Implemented (both directions); busy controls during a tool round wait for DE25b–d |

### DE43a — synchronous SDK (implemented)

`durable_sync_api.py` starts one daemon thread
(`pipy-durable-sync-loop`) with its own event loop and builds the async
`DurableProductSession` there; every blocking call is a coroutine on that
loop. Calls from several threads share the one product session, so its
admission rules apply unchanged. A call on the loop
thread refuses `reentrant`. Close marks the facade closed under a lock
(calls scheduled earlier stay ordered before it), closes the product
session, which joins real work and releases the lease, then cancels
remaining waiters, stops and joins the loop. A waiter cancelled that way
gets `closed`. `completed()` attaches one completed watch for the facade's
lifetime and drains it, so the view includes every commit acknowledged
before the call; a watch that ended is dropped and reported as `closed`
(during close) or `unavailable`, and the next call attaches a new one. A
`KeyboardInterrupt` in a waiting thread detaches that wait only; the
accepted work stays owned until close. An interrupt during `close()` is
raised after close has joined that work.

Acceptance (`tests/durable/test_sync_product_session.py`, SQLite):

- create, keyed submit and its replay, resume, submission status and wait,
  inspection and the completed view; profile-free reopen dispatches nothing;
- close is idempotent, later calls refuse `closed`, the store is released
  to the async factory at once, no loop thread survives;
- unsupported factory options refuse before the store exists, a missing
  store refuses without a thread, a second writer on an open store refuses;
- a submit from another thread while a run executes refused
  `already_admitted` (until DE43c3; it now queues as a follow-up); close from a third thread waits for the running
  provider call, and both threads finish; a SIGINT during close is raised
  only after that join;
- a `completed()` waiting while close ends its watch refuses `closed`; a
  watch that ended otherwise refuses `unavailable` once and is replaced;
- **async start, SIGKILL after the unsafe tool's effect, sync continue,
  async reopen:** the sync reopen settles one uncertain error receipt under
  the original call with unchanged effect counts, admits a second input as a
  second run, and the async reopen (the TUI's factory) shows both runs and
  runs nothing;
- **sync start, SIGKILL at the same cut, async reopen:** the async reopen
  finishes the run with the same evidence.

The TUI's own loop thread is folded onto `durable_sync_api._LoopOwner`
(thread name `pipy-durable-tui-loop` kept); `pipy durable rpc` uses the same
owner. One change at the edge: an interrupt while the TUI joins its loop at
disconnect is raised after the join instead of leaving the thread running.

### DE43b — `pipy durable rpc` (implemented)

Delivered in `durable_rpc.py` ([user docs](../durable-rpc.md)), acceptance
in `tests/durable/test_durable_rpc.py`. Sequence keys: an additive
`durableKey` field on the ordinary events (the projection's fact key), not a
separate record; a new process replays every committed fact under the same
keys before it reads a command. Differences from `--mode rpc`, named in the
user docs: no `message_update` (DE26), no system message events (the system
prompt is not a committed entry), `prompt` while a run executes refused
`already_admitted` until DE43c3 (it now queues, see below), EOF waits at most 120 s for the active run.

Work order as written:

Serve the ordinary framing (LF-delimited JSON objects, `id` echo, the
31-command vocabulary of `rpc.py::_KNOWN_COMMANDS`) from one store:

- `prompt` admits (with the request `id` as `request_id`, so a client that
  lost the response can resend it and get the same submission) and resumes
  on the loop owner; the response carries `disposition: "started"` after
  the admission commits. Agent events come from the committed event
  projection (`event_projection.py`) and use the ordinary RPC event
  serializer, as the TUI feeds the ordinary reducer. Nothing is emitted
  before its commit.
- `get_state`, `get_messages`, `get_last_assistant_text`,
  `get_session_stats` (committed usage settlements) and `get_commands`
  (empty: no extensions on the durable path yet) read the completed view.
- Every other command returns the ordinary well-formed error response with
  a fixed `unsupported` reason, as the TUI refuses commands.
- Startup resumes an unfinished run once (reconnect after a killed RPC
  process). EOF closes the product session and releases the store.

Acceptance: the RPC disconnect/reconnect cut (kill the RPC process under
active work, start a new one on the store, one result, no repeated effect);
responses and events for `prompt`, `get_messages` and `get_state` compared
with the ordinary RPC for the same fake wire; stable sequence keys (each
event names the committed entry or task it projects, so a reconnecting
client can skip what it already has; whether that is an additive field on
the ordinary events or a separate `durable_seq` record is decided in this
slice); the ordinary automation comparison gate stays green.

### DE43c — busy controls

Original DE43c delivery (superseded by DE29h and DE43c2 below): RPC routes `steer`,
`follow_up`, `abort`, `compact`
and the model, thinking, queue-mode and auto settings to the product
counterparts both SDKs share (`abort_retry` has none and refuses directly), so all three modes report the same
`incompatible` refusal before any write, while a run executes and while
idle, and the run continues unchanged (`test_durable_rpc.py`,
`test_sync_product_session.py`). No control commits anything yet, so the
SIGKILL-around-commit acceptance below starts with the first capability.
Still waiting: busy admission over the DE19 inbox (steer, follow-up, prompt
while busy), the public conversation abort (DE16l) and DE25's round abort,
a retry-attempt cancellation for `abort_retry`, a durable configuration
document (DE18 submission policy) and compaction (DE27).

Work order as written:

Steering and follow-up need busy product admission (the private DE19 inbox
made public); abort needs the public conversation abort that DE16l still
refuses for a bare generation root; `abort_retry` maps to cancelling the
selected run's retry attempt; model, thinking and queue-mode changes while
running need a durable configuration document (DE18 submission policy) or
stay refused. Acceptance: abort, retry and compaction or config while
running, each with a SIGKILL on both sides of its commit, on the RPC and the
sync SDK; Pi `harness-submissions`, `harness-ownership` and
`harness-failed-run-inbox` as the reference. Compaction waits for DE27.

#### DE43c2 — explicit busy inputs (work order, baseline `aa4faec2`)

- DE18d/DE19a–d and DE31b provide keyed admission, a committed inbox, placement
  at postTools/final boundaries and failed-run settlement. Expose text
  `steer` and `follow_up` on RPC and both SDKs. Admit on the Session line into
  the bound active run, including before its first resume. Use Pi's
  `whenIdle: "reject"` so a late control cannot start an unrelated run.
  A known input key replays first, including after settlement. Product
  stores predating run membership cannot guarantee placement and refuse.
  Empty text reports the product code `invalid_request` across the three
  durable interfaces. RPC's legacy `prompt` retains its framing error.
  The event projection uses the run's submission entries to emit starts for
  successors and place additional users in the same turn. The completed
  view counts queued input submissions for RPC `pendingMessageCount`.
- Exercise running and idle, Memory and SQLite, lost acknowledgements and
  SQLite SIGKILL before and after each control's commit through RPC and
  the sync SDK. Use Pi 1.5.0 `harness-submissions`, `harness-ownership` and
  `harness-failed-run-inbox` as the oracle.
- DE29h already serves manual `compact` while executing and idle through
  all three interfaces. DE30a/f supplies reset and handoff, which change
  context. Neither operation persists host policy.

#### DE43c3 — busy prompt, submit and in-commit admission (implemented)

The durable active run determines admission on the Session line. All input
forms share the conversation's request-ID namespace. A known key returns its
current receipt before policy checks. A fresh input on an active run queues
as a follow-up by default, or as a steer with SDK `when_busy="steer"` /
RPC `streamingBehavior: "steer"`. SDK `when_busy="reject"` and a busy
continue refuse `busy`. Stores predating run membership keep their legacy
single-input restriction. A busy host submission rolls back with its callback.

If the final boundary commits first, an ordinary SDK submit waits for the
finishing resume before starting an idle run. This preserves explicit resume
ownership. A host transaction already owns the Session line and keeps its
existing finishing-resume refusal. RPC first tries busy-only admission while
its resume is alive. An idle result lets that resume finish its event drain
before RPC starts a new one. The prompt response reports placement from the
committed receipt (`queued` without a run ID and `started` with one).
Idle admission behind kept items drives the successor even when the new input
itself remains queued. Idle, the busy policy does not apply: the new input
queues as a follow-up behind the kept items, also with `when_busy="steer"`.

Ordinary SDK admissions run in call order: each waits for the one before it.
With none ahead and nothing executing, the admission queues on the product
control before its first await, so a `resume()` called after it runs what it
admits. Otherwise it meets the run on the Session line once the one ahead has
finished: a known key replays and an active run queues the input. While a
`resume()` or an idle `compact()` owns execution, an idle result waits for that
owner and admits there; a continue called during a `resume()` stays `busy`,
decided when it is called, even if that resume ends while it waits (round 10).
A continue during an idle `compact()` meets the run it drives on the Session
line too and refuses `busy` without a write; with no active run it waits for
the compaction and admits (round 11). The host commit refuses a fresh idle
start while a `compact()` call is pending (admission to result, also in the
handoff after a resume it was admitted during), as during a finishing
`resume()`: that owner would run it (rounds 13 and 14); queueing on a run the
compaction drives stays allowed. Decision (round 17, replacing the ordinary
fence of rounds 15 and 16): the handoff of a `compact()` admitted during a
`resume()` drives only when, under the product control, the latest run is
inactive. Otherwise (a refused or failed resume, or a fresh start admitted
since) it waits for the next explicit `resume()`, whose scheduler finishes it,
so a compaction never executes a run nobody resumed. An ordinary fresh start
is then admitted at once, with no compaction fence. RPC tracks the compactions
it sent during a run; they drive nothing a later prompt starts, so that prompt
resumes at once instead of waiting behind them, except while a handoff drive
runs, which drives a prompt queued on its run like an idle compaction (round
18), and `isStreaming` stays false
for a run only an idle `compact` drives (documented), also a handoff run that
starts while the RPC resume, its product resume returned, still drains
(round 19: `isStreaming` holds only while that product resume runs); a
prompt admitted while the RPC resume only drains (its product resume
returned) schedules its own follow-up resume, after the compaction here
when one drives, so it never stays queued if that run ends without placing
it (round 31); a resume scheduled behind a draining one rechecks after that
drain whether a compaction here now drives and then waits for it instead of
registering beside it (round 32). Decision (round 33, simplifying rounds 19
and 32): `isStreaming` holds only while the RPC's product `resume()` holds the
product control and executes, not while it waits behind a handoff, so no
window between a handoff's idle check and its drive can report it. A drive
executes the run any compaction's summary drain starts while it drives (also
another pending compaction's; one admitted meanwhile that is still pending
when the drive returns finishes through its own call) (round 20: two `compact()`
calls beside a failed resume; the later handoff drove first and paused the
run the earlier summary started, which the earlier handoff then left to a
further `resume()`). Decision (escalation at round 20): the drive treats every
compaction it executes as its own placer instead of adding per-handoff run
ownership, a one-line rule rather than more bookkeeping. The drive follows
its run chain back from the latest run to a summary it executed, run by run
(round 21: an observer that saw only the last run of the chain paused the
scheduler early). Decision (round 23, simplifying rounds 20 and 21): any
`pi.compaction` task counts as the start of a drive's run chain, not only the
compactions the drive read when it started; a compaction admitted after
that read runs on the same scheduler, and the run its summary starts was
otherwise paused early. After its scheduler pauses, still under the product
control, a drive checks once more for an active latest run a compaction's
chain started (a summary that finished between its last check and the
pause) and executes it too (round 24); an ordinary `resume()` does the same
(round 25). Decision (escalation, rounds 25 and 26): one rule for both, any
newer run after the pause, active or already ended (it returns the newest
run's result), since under the product control nothing else
can start one. Following such a run waits for no compaction admitted since
the first pass; that one finishes through its own call (round 34), and a
newer run that already ended is only read, with the scheduler left paused and
no deferred boundary committed (round 36); a
handoff that gets the control after another drive finished its compaction
returns that result instead of driving (round 35).
Decision (round 21): RPC refuses a `prompt` `unsupported`
from the events written before its admission, not inside the admission's
commit; a boundary of the running run that commits a shape the projection
refuses just before the admission lets that prompt in (answered as usual,
the stderr notice marks where the events stop). Checking in the commit would
run the event projection inside the Session line for every busy prompt; the
input itself is durable and readable either way (documented in
`docs/durable-rpc.md`). Only a `resume()` or a compaction drive owns
execution for the admission chain; a reset or another holder of the product
control executes nothing, so a `submit()` beside it queues on the control at
once and keeps its place ahead of a later `resume()` (round 22). On a
legacy unkeyed store the ordinary input keeps `already_admitted` throughout.
Decision (review rounds 1 to 3): one FIFO chain replaces DE18a's in-flight
reservation, under which a different request ID was `busy` at once. The
reservation either refused inputs Pi's Session line orders (beside a pending
start, before the first resume, on a compaction-driven run) or, when bypassed,
let a later call commit before an earlier one. Cost: a call behind an idle
start that waits for an executing owner waits with it. Pinned by
`test_initial_submission_identity.py` and `test_product_lifecycle.py`. A
finished admission releases the chain (no task or payload stays referenced).
On a legacy unkeyed store an ordinary input refuses `already_admitted` with
or without `when_idle="reject"`; only `steer`/`follow_up` tell `incompatible`
(active) from `idle`. Decision (review round 4): the durable TUI drives its own
runs, so its prompt passes `when_busy="reject"` and a prompt beside a held run
refuses `busy` instead of queueing an input its transcript would not show.
Decision (review round 6): RPC starts no resume beside an idle `compact` of its
own. The compaction drives a prompt queued on its run; the last RPC
compaction to end starts the resume for what remains (an empty `no_input`
stays quiet), so `isStreaming` keeps reporting the RPC resume only (rounds 7
and 8). EOF drains that resume too. A busy admission validates the run's
retry evidence before its first write, as an idle one does (round 8).

Pi 1.5.0 at `f9a26365`: `harness-submissions` covers idle placement, busy
rejection, key replay and reopen. `harness-ownership` covers a held owner
remaining busy. `harness-failed-run-inbox` covers keep, continue and
withdraw. Native acceptance uses `test_busy_inputs.py` (Memory/SQLite,
host rollback, finishing resume, concurrent busy inputs and inputs beside
an idle start, call order and first payload behind a held scheduler pause, released
chain tasks,
idle steer behind kept items, RPC and sync SDK SIGKILL before and after the busy commit),
`test_compaction_busy.py` (busy input on a compaction-driven run),
`test_submission_admission.py` (legacy unkeyed store during a resume),
`test_durable_tui_compact.py` (TUI prompt refuses beside an active run),
the RPC prompt on a compaction-driven run in `test_busy_inputs.py`,
`test_product_hold_cases.py` and `test_submission_settlement.py`.

#### DE43c4 — abort, retry abort and effective configuration (implemented: abort)

Delivered: `abort()` on `DurableProductSession` and `DurableSyncSession`
and the RPC `abort` command (user docs:
[durable RPC](../durable-rpc.md#busy-controls-de43c),
[product session](../durable-product-session.md), [SDK](../sdk.md)).
Decided in the slice:

1. **Authority from the plain mark.** `conversation_children.plainly_marked`
   replaces DE31c2's `owner_aborted`: a plainly marked task (no
   `abortReason`) has cleanup authority in every conversation, not only in
   a task-owned one. Reserved work is marked plainly only by a conversation
   abort, an ordinary owner's cascade, a nested call's caller or a provider
   leaf abort (which marks an `_ordinary` leaf), so the rule changes nothing
   for those and stays derived from durable state after a restart.
   `mark_conversation` drops its reserved-root refusal (DE31h decision 44 is
   superseded), and `scheduler._ordinary_capture` reads ownership whenever a
   row is marked (one line, `scheduler.py` stays at 2420 lines;
   `session_core.py` is unchanged). Three older tests that set a plain mark
   on a reserved task directly see it cleaned now: `test_resolution.py` and
   `test_resolution_races.py` pause dispatch before the mark (they examine
   the marked row), and `test_tool_nested_abandon.py` expects the marked
   model-issued caller `aborted` instead of held (round 4). Reason: the generation's abort handler
   already closes every phase (request, tools, finish/drain); only the
   authority was missing.
2. **A phase's handle keeps its refusal.** `TaskConversationTx`'s handle
   abort of an ownerless conversation from the main drain still refuses
   `not_supported`: the product owns its run's abort, a background task
   aborting it is not a product control. Only the host's
   `aabort_conversation` and the product reach the ownerless root.
3. **Product surface.** `abort()` returns `None` (Pi's
   `Conversation.abort()` returns nothing; RPC's response has no data);
   `resume()`, `inspect()` and `completed()` read the aborted run. It takes
   no options (`incompatible`).
4. **Who executes the cleanup.** `abort()` executes nothing itself
   (review round 1: a drive of its own enabled the whole scheduler, so a
   background compaction could drain and run an input admitted after the
   mark, and it raced a first `resume()` opening its scheduler). The mark
   is one scheduler-free commit (`ordinary_abort.mark_scope` in
   `Session.acommit`) behind the same checks a `resume()` makes before it
   writes: `profile_required` without a profile, `incompatible` when the
   tool catalog or a version changed (`_preflight`), so a mark a later
   `resume()` would refuse is never written. A resume or a compaction
   drive that already executes runs the cleanup (its scheduler sees the
   mark), and `abort()` waits for it; otherwise the next `resume()` ends
   the run `aborted` (no provider request), also a retry's
   `resume(selection)` and a marked compaction beside a newer run. RPC
   drives its runs, so its `abort` starts a resume when nothing executes
   there, and answers after that resume. No host-commit admission changes.
   Review round 2: the checks are skipped while a resume or compaction
   drive executes past its own preflight (round 3: not before it), whose
   scheduler retires the marked work, also live nested calls a cold
   preflight refuses; include the retry evidence `select_run`
   validates (a valid retry still needs `resume(selection)`), and a version
   refusal is `incompatible`. `abort()` waits only while a resume or a
   compaction drive executes, not for a `compact()` parked until the next
   resume. RPC starts its cleanup resume only for work the abort marked and
   answers the resume's refusal (`selection_required`) when marked work is
   left.
5. **Inbox.** As Pi's `abortConversation`, the mark's commit withdraws the
   queued inputs (`unanswered`/`aborted`); an input admitted after the
   mark stays queued for the next run (an abort is no `afterFailedRun`
   ending). With nothing live it only withdraws queued inputs.
6. **Completed view of an aborted round.** The round the abort handler
   closes holds results the tool task's abort saved from a receipt, the
   task's own result, or ones the generation wrote (`unstarted_result`,
   `ended_result`: `aborted`, `interrupted`, `tool_unavailable`, or the
   task's ending). `tool_graph.aborted_round_slot` validates those for a
   generation whose outcome is `aborted`; before DE43c4 the view refused
   such a store (`capture_error`). While the round is still open,
   `aborted_result_id` reads a receipt the call's abort saved before the
   generation closes it (review round 1). Review round 2: a generation-
   written result must equal the whole message the writer writes apart
   from its request ID (round 3: its canonical stored value, every
   persisted field); a pre-DE25 inline result of an unoffered call, which
   the handler keeps, must be the message that writer wrote. Every round of
   an aborted generation is read this way (round 3), so no generation-written
   result passes as a legacy inline one. A call's task is the one that wrote
   its result, else the newest of its owner and input: an operator's tool
   retry leaves the replaced task beside its replacement (round 4).
   The tool-details ABI is unchanged.
7. **`abort_retry`.** Refused `incompatible` in RPC and both SDKs: no
   operation cancels one retry attempt (DE17 backoff, DE19c operator
   retries); a later slice owns it.
8. **Configuration.** `configure` and the RPC model, thinking, queue-mode,
   auto-compaction and auto-retry commands keep refusing `incompatible`
   while running and idle. Effective configuration needs a durable product
   settings document read at prepare and at the inbox boundaries, and a
   model change needs a new header selection binding (the header pins the
   profile's selection); that is its own slice (DE43c5), not a patch here.
   Refusals commit nothing, so there is no SIGKILL acceptance for them.
   Superseded by DE43c5 (below).
9. **TUI.** Escape in the durable TUI still shows its notice; wiring it to
   `abort()` is a DE42 follow-up (the row there is unblocked). Done since
   (2026-12-10): Escape calls `abort()`; see the
   [DE42 follow-ups](2026-12-09-durable-de42-followups.md#escape-aborts-2026-12-10).

Acceptance (`tests/durable/test_product_abort.py`, Memory and SQLite
through the `stores` fixture; `test_product_abort_modes.py`, SQLite):
abort while the provider request runs (follow-up withdrawn, run and its
input `aborted`, the next input answers); abort during a tool round (the
call's effect blocks: the abort waits for its physical exit; one result,
one application, the completed view reads the closed round, the next
request carries it); abort after the call saved its receipt (the result
is kept, readable in the open round); abort while the first `resume()`
opens its scheduler; idle abort of an unresumed run (marked, the next
`resume()` ends it with no provider request) and with nothing live (no
write); `incompatible` before any write when the catalog changed;
`profile_required` without a profile;
`abort_retry`/`configure` refused running and idle; the sync SDK from
another thread; RPC `abort` running and idle (`agent_end` before the
response, `isStreaming` false, no pending message); SIGKILL before and
after the abort's commit through RPC and the sync SDK (before: the next
process finishes the run and its follow-up; after: it ends the run
`aborted` with no provider request). Review round 2 added: an executing
resume skips the cold preflight, a parked `compact()` does not hold the
abort, retry evidence and a changed task version refuse `incompatible`
before writing, RPC answers its cleanup resume's `selection_required` and
starts no resume for unmarked work, and
`test_aborted_round_values.py` (an extra block refused, a pre-DE25 inline
result kept); each fails on the round-1 repair. Round 3: a resume before
its preflight does not skip the checks, every persisted field and the
`_closed_links` routing of an aborted generation's rounds; each fails on
the round-2 repair; round 4: the replacement of a retried call. Core:
`test_compaction_blocking.py::test_a_conversation_abort_aborts_the_waiting_generation`
(Pi "is aborted with its generation by Esc": compaction and generation
both `aborted`), `test_conversation_abort.py` (a reserved root is marked
with its siblings), `test_conversation_host.py` (the host's abort of an
ownerless conversation ends its run). Without the change 19 of the 25 new
product cases and all six core cases fail; the six refusal pins (changed
catalog, `abort_retry`/`configure`) pass on both.

Work order as written:

These controls need scheduler cancellation and prepare-time policy ownership
beyond input admission. Keep the DE43c running/idle, cross-interface and
two-sided SIGKILL acceptance for each newly effective control.

- DE16l, DE25 and DE31h supply abort cleanup and owned-conversation abort.
  `ordinary_abort.mark_conversation` still rejects a bare reserved
  generation root. Extend that authority and cover the product scheduler's
  mark, physical join, inbox withdrawal and recovery before exposing `abort`.
- `abort_retry` needs cancellation scoped to one retry attempt. DE19c
  records operator retries and DE17 persists backoff deadlines. Neither
  exposes cancellation for one attempt. Both SDKs
  expose the same explicit refusal as RPC.
- `pi.agent` already stores model and thinking selections. The product binds
  its provider/model and request template on open. Setters and cycling need
  a way to resolve and apply a changed selection at the next prepare.
  Queue modes, auto-compaction and auto-retry need durable product settings
  read at the corresponding execution boundary. These controls refuse
  `incompatible` while running and idle.

#### DE43c5 — durable configuration while running and idle (implemented)

DE43c4 decision 8 left `configure` and the RPC model, thinking, queue-mode,
auto-compaction and auto-retry commands refused `incompatible`. DE43c5 makes
them effective.

What Pi does (Pi durable 1.5.0 at `f9a26365` and the ordinary coding agent's
RPC as the reference for the commands):

| Command | Pi while running | Pi while idle | Durable pipy (DE43c5) |
| --- | --- | --- | --- |
| `set_model` / `cycle_model` | Accepted; `Conversation.configure` writes `pi.agent.model` in one commit, the generation reads it at its next prepare | Accepted, same | Idle: accepted, one commit rebinds the header selection. Running: `busy` (limit 1) |
| `set_thinking_level` / `cycle_thinking_level` | Accepted; `pi.agent.thinkingLevel`, read at the next prepare | Accepted, same | Accepted; the settings document, read at the next prepare |
| `set_steering_mode` / `set_follow_up_mode` | Accepted; `HarnessSettings` are read at every resolution, so the next inbox boundary uses them | Accepted, same | Accepted; the settings document, read inside each inbox boundary's commit |
| `set_auto_compaction` | Accepted; `settings.compaction` read at the next prepare | Accepted, same | Accepted; the settings document, read at the next prepare (threshold) |
| `set_auto_retry` | Accepted; `settings.retry` read at the next failed attempt | Accepted, same | Accepted; the settings document, read when the next failed attempt is charged |

Decided in the slice:

1. **One product settings document.** `pipy.product.settings` (session
   scope, version 1, a JSON object) holds the fields a host set:
   `steeringMode`, `followUpMode`, `autoCompaction`, `autoRetry`,
   `thinkingLevel`. An absent field follows the host (the profile and the
   `settings` source). `configure` writes it in one commit with nothing else;
   a refused call writes nothing. Session scope, because Pi's `HarnessSettings`
   are harness-wide: a task-owned child conversation's boundaries follow the
   same queue modes. Reason for one document instead of `pi.agent`: native
   `pi.agent` is read only with an agent source (DE21c) and stores no queue
   or policy fields.
2. **Where each field is read.** Queue modes: inside each inbox boundary's
   commit (`inbox.prepare_boundary` reads the document when it is stored),
   so a boundary in this process, in the next one and after a SIGKILL reads
   the committed modes and no product has to be open. Thinking, auto-retry
   and auto-compaction: the product reads the document at open and adopts
   each committed change from a commit listener, before that commit releases
   the line, so a read ordered after the commit sees it. It hands the
   committed values to the generation through getters read at prepare
   (thinking level, compaction threshold) and when a failed attempt is
   charged (retry). One writer per store (the lease) makes that copy the
   committed state. The stored auto-compaction switch is the conversation's,
   like Pi's `setAutoCompaction`: it also sets aside a `modelOverrides`
   entry's `enabled`. A prepared request keeps the
   level it was prepared with (its checkpoint), so a change never alters a
   request in flight, also across a SIGKILL.
3. **Model through a new header selection binding.** `configure(profile=…)`
   with a profile for another provider/model: under the product control,
   with every task of the store terminal and nothing executing, one commit
   replaces the header's `selection` and `template` (the old template with
   the new provider and model) and appends the previous binding to the
   header's `bindings` list with `through`, the newest task ID then. A
   generation up to `through` validates against the binding it was seeded
   with (by its run: a run's generations, retries included, keep the
   binding of the run's first generation), later ones against the current
   one. The product takes the new profile when that commit publishes
   (a refused change leaves the bound one) and, when its scheduler is open,
   rebinds the three built-in
   definitions (generation, tool, compaction) with the new recovery catalog
   (`definition_publication.rebind_builtins`, refused while the scheduler
   runs anything). Each `configure` call is atomic, decided against one
   committed revision: its first commit stores the settings when no
   profile or the bound selection's is named (writing no binding, keeping
   the bound profile); for another selection it writes nothing and refuses
   `busy` while any task is live, else it rebinds under the product
   control, whose commit decides the same way again. Concurrent calls take
   effect in some serial order, not necessarily call order; a rebind waits
   for a control holder (a finishing resume) without holding up
   settings-only calls, and, like every owned product operation, a
   cancelled caller does not withdraw a change already started. Openers that
   predate `bindings` refuse such a store `incompatible` (they would check
   old runs against the new template). A reopen names a profile for the
   current selection, as before (`incompatible` otherwise).
4. **Thinking level.** Pi's levels (`off` … `max`), `invalid_request`
   otherwise. Stored as given and mapped per request like the profile's own
   level (`map_thinking_level`: a level the model lacks sends no reasoning).
   The effective level is the document's, else the profile's, else `off`.
5. **SDK surface.** `configure(*, profile=None, thinking=None,
   steering_mode=None, follow_up_mode=None, auto_compaction=None,
   auto_retry=None)` on `DurableProductSession` and `DurableSyncSession`
   (`None` keeps a field); other options refuse `incompatible`, a bad value
   `invalid_request`, before any write. `configuration()` returns the
   effective `DurableConfiguration` (provider, model, thinking level, queue
   modes, auto-compaction for the selected model, auto-retry), read from one
   committed revision: the header's selection and the stored document
   together with the profile bound to it, whose defaults it reports. A
   read-only viewer refuses
   `configure` `read_only` (unchanged).
6. **RPC.** `set_steering_mode`, `set_follow_up_mode`,
   `set_auto_compaction`, `set_auto_retry` and `set_thinking_level` take
   the ordinary arguments and answer with the ordinary error text for a bad
   one. `set_thinking_level` and `cycle_thinking_level` write a
   `thinking_level_changed` event after the response when the level
   changed; `cycle_thinking_level` answers `null` for a model without
   reasoning and cycles `available_thinking_levels` otherwise. `set_model`
   builds the profile for `provider`/`modelId` from the catalog as the
   command line does (unknown: `unknown provider/model`) and answers
   `{provider, id}`. `cycle_model` cycles the catalog's models with
   configured auth in catalog order and answers `{model, thinkingLevel,
   isScoped: false}`, or `null` with fewer than two. `get_state` reports the
   effective configuration. Refusals keep the `DurableProductError` code as
   the error string.

Limits (refused with a documented reason, owned by a later slice):

1. **A model change while a run or any task is live** refuses `busy`
   without a write. Pi applies it at the next prepare; native generations
   and tool tasks validate the header's run binding at every phase, and a
   reopened run must find the selection its prepared request used, so a
   mid-run switch needs a generation that rebinds its provider and a
   recovery that keeps both selections — recovery machinery, not a setting.
2. **`abort_retry`** keeps refusing `incompatible` (DE43c4 decision 7).
3. **The compaction's own summary request** keeps the profile's thinking
   level; only generations read the document's.
4. **A retry of a run seeded before a model change** refuses
   `incompatible` before writing: its retried request names the old model,
   which the rebound generation definition cannot send.
5. **The read-only viewer** reports `thinkingLevel` `null` and the default
   queue modes as before; it does not read the settings document.

Acceptance (`tests/durable/test_product_configure.py`, Memory and SQLite
through the `stores` fixture; `test_product_configure_modes.py`, SQLite):
follow-up mode `all` set while a run holds places both queued follow-ups in
one successor run (default: one at a time), steering mode `all` the same
for two steers, both kept by a reopen; thinking set idle reaches the next request
and survives a reopen, set while the provider request runs leaves that
request unchanged and reaches the next turn; auto-retry off ends a failing
run after one attempt; auto-compaction on starts the threshold compaction the
default leaves off; a model change idle sends the next run to the new model,
keeps the old run readable, refuses its retry `incompatible`, refuses `busy` while a
run is live with nothing written, refuses a reopen with the old profile;
`configuration()` and every bad value; the sync SDK from another thread
while a run executes; RPC every command running and idle with `get_state`
and the ordinary errors; SIGKILL before and after the `configure` commit
through RPC and the sync SDK (before: the next process uses the old values;
after: the new ones, at its first boundary).

### DE43d — read-only viewer (U56)

Coordinator decision 2026-12-02: option A. Delivered as an SDK surface:
`durable_viewer.py`, `open_durable_viewer(path, workspace=...)` /
`DurableViewer` ([user docs](../durable-viewer.md)). One `mode=ro`,
`query_only` SQLite connection without the `PathOwner` lease, no raw file
descriptor of the database (closing one would drop a same-process writer's
POSIX locks); the product binding is checked as by the factories. A second
connection beside the owner in one process is outside the ownership
contract, so the viewer registers its database inode
(`ownership.claim_viewer`): it refuses `busy` on a store its process owns,
and an owner open of a store a viewer of the same process has open refuses
before touching the database. The viewer is for another process than the
writer.
`completed()` and `inspect()` read through `SqliteStorage` and accept a
capture only when `PRAGMA data_version` is unchanged across it (bounded
retry, then `busy`); `changed()` / `wait_changed()` poll `data_version`.
Every write or execution call refuses the new product code `read_only`
before storage. Acceptance (`tests/durable/test_durable_viewer.py`): beside
a live writer process (sees its later commits by polling), table contents
unchanged by every refused call, a torn read is read again, a store owned in
the process refuses, and after a SIGKILL the viewer is the first connection
on the crash-left WAL, leaves it and the tables unchanged, stays open while
the next writer process recovers the run and sees that recovery. The RPC
and TUI modes followed in DE43d2 (below).

#### DE43d2 — read-only RPC and TUI modes (implemented)

Delivered in `durable_rpc_viewer.py` and `durable_tui_viewer.py` on the SDK
viewer ([user docs](../durable-viewer.md#read-only-rpc-and-tui-de43d2)),
acceptance in `tests/durable/test_durable_viewer_modes.py`. Decided in the
slice:

- **Surface.** A `--read-only` flag on `pipy durable rpc` and `pipy durable
  tui`, not a new action: the same framing and screen, opened through
  `open_durable_viewer`. It takes `--store` and `--workspace` only; a
  profile, `--thinking`, `--no-tools` or `--restart-limit` with it refuses
  `invalid_request` (a viewer runs nothing, so they would mislead). Without
  the flag both commands are unchanged.
- **Follow.** `ViewerFollow` (in `durable_viewer.py`) polls `changed()` every
  50 ms on a private daemon thread and reads `completed()` on a change; a
  capture refused `busy` is retried at the next poll, any other failure
  ends the follow once (RPC: a stderr notice, reads still answer; TUI: an
  error line). A poll sees the committed state, not every commit in
  between. The committed projections take a coalesced state as the commits
  that led to it: on Memory and SQLite the baseline plus the final state
  project the same RPC records and TUI rows as every per-commit snapshot.
- **RPC records.** The writer's event writer is shared
  (`CommittedEventWriter`), so the viewer writes the writer's records under
  the same `durableKey`; a read projects the view it answers from before
  responding (events precede the response that shows their facts). `prompt`,
  `bash`, `abort_bash`, `compact` and every busy control or setting answer
  `read_only`, the viewer's product code, before anything is read or run;
  the rest stay `unsupported`. `get_state`: `model` from the store's
  committed selection (`DurableViewer.model`), `thinkingLevel` `null` (not
  recorded in the store), `isCompacting` from the committed `pipy.live`
  (`DurableViewer.compacting()`), `isStreaming` from the written events (a
  started run not ended: running elsewhere, or left by a killed writer).
- **TUI.** The writer TUI's transcript sink and projection without a watch
  (`viewer_feed`), applied to the baseline and each polled state; no
  working row (nothing runs here). Typed lines and hotkeys other than
  Ctrl+O show a notice and are not sent.
- **No new lease rule.** The viewer's DE43d rules hold: another process
  than the writer; a store this process writes refuses `busy`.

Acceptance (SQLite unless noted): replay equal to the writer RPC's live
events and reads equal to its answers; every write command `read_only`
with the tables unchanged and the `bash` command not run; a missing store
refuses before a line is read; beside a writer process blocked after its
admission, the run's later events by polling alone and `isStreaming`
until its end; across a SIGKILL after the unsafe tool's effect, tables and
WAL unchanged and effect counts unchanged while only the viewer has the
store open, then the next writer's recovery written once (one uncertain
result under the original call) and equal to a fresh viewer's replay; the
coalescing property on Memory and SQLite; the read-only TUI in a PTY beside
a writer process through its SIGKILL and the next writer's recovery
(painted once), `/quit` restoring the terminal. Not covered: a viewer
beside an RPC writer process (the writer kind does not matter to the
viewer; DE43g covers the RPC writer), and a busy viewer under sustained
commits (the SDK viewer's bounded retry, DE43d).

Work order as written:

Pi's `readOnly` harness recovers nothing, rejects every commit with writes
before it reaches storage, rejects `resume()` and never wakes. The native
store has one `PathOwner`; DE10 passive inspection already reads without
writing logical records.

**Owner decision needed.** (A) The viewer opens without the lease through
the passive inspection path and polls committed changes beside a live
writer (SQLite WAL read snapshots); writes and resume refuse before
storage. (B) The viewer takes the lease and refuses while a writer holds
it. **Recommendation: A**, because a viewer beside the running TUI or RPC
process is the use case, and passive reads are already supported; it needs
a watch that wakes on another process's commits (SQLite `data_version`
polling) instead of in-process publications.

### DE43e — host-commit API (implemented)

Delivered in `durable_product_api.py` (`DurableProductSession.commit`,
`DurableHostTransaction`, exported from `pipy_harness.sdk`) and
`durable_sync_api.py` (`DurableSyncSession.commit`); acceptance in
`tests/durable/test_host_commit.py` (Memory and SQLite through the
`stores` fixture, SIGKILL on SQLite), user docs in
[durable-product-session.md](../durable-product-session.md#host-commit-de43e)
and [sdk.md](../sdk.md). Decided in the slice:

- `host_tx.document(name)` is the conversation document `host.<name>`
  (version 1, `latest`/`initial`, a JSON object, created by its first
  acquisition); `host_tx.append_entry(kind, data)` takes the host's own
  kind (not `pi.`/`pipy.`) and stores no model message.
- A display-only entry refused `no_input` before the conversation's first
  admission. DE43f lifted that (coordinator decision 2026-12-02: follow Pi
  1.5, whose `Tx.appendEntry` has no admission check and whose
  `Conversation.submit` appends a `kind`/`data`-only write at once):
  `product_binding._structure` now accepts display-only entries (no model
  message, head, edit or task owner) before the first run.
- Errors: the callback's own exception passes unchanged; a refused commit
  is a `DurableProductError` (`invalid_request` for an admission after a
  table write, a second admission, a stale `host_tx` or a callback that
  returns before its admission; `unavailable` for an admission failing after
  its first write or a storage failure). Product calls from the callback,
  or from a task it starts while it runs, refuse `reentrant` (a context
  variable, so a task left behind may call once the commit ended).
- The commit does not take the product control: host writes alone commit
  while a run executes. Since DE43c3 an input admitted there follows the
  `submit` policy: it queues on the active run as a follow-up by default,
  `when_busy="steer"` queues a steer and `when_busy="reject"` refuses
  `busy`; a busy continue refuses `busy`. Once the run settled while its
  `resume()` still owns execution, a fresh idle start refuses
  (`already_admitted`, a continue `busy`): the commit holds the Session
  line and cannot wait for that resume.

Pi comparison (`harness-submit-in-commit.test.ts` at the pin, whose 36
cases with `harness-continue.test.ts` DE18d ran): the host's own check and
writes in one commit with one admission; a later throw rolls everything
back; a Storage failure on either side of COMMIT leaves nothing or all,
also after reopening with the repeated key; request-ID deduplication, also
before `whenIdle` reject and busy; rejections before any write may be
caught; `ReadAfterWrite` after a table write and for a second admission; a
continue through the commit and a busy continue; the commit only admits.
Not mapped: queued write submissions (DE43c3 maps busy input and
steering, see above), the tool and task conversation handles (DE31),
telemetry spans, and a foreign or wrapped transaction (`host_tx` is bound to
its product; DE18d pins the internal refusals).

Work order as written:

Pi lets a host write and submit in one transaction
(`harness.commit(async tx => …)`, `conversation.submit(tx, draft)`). The
coordinator moved the public form from DE18d to DE31/DE43 (2026-12-01).
Design:

- `DurableProductSession.commit(callback)` runs `callback(host_tx)` inside
  one `acommit()` on the product's Session line and returns its value after
  the commit is durable. `host_tx` exposes only `submit(content, *,
  request_id, when_idle, when_busy)` (`when_busy` since DE43c3) and `submit_continue(*, request_id)` (DE18d's
  `_submit_in_commit`), a host document write in a `host.` namespace of the
  product conversation, and a display-only custom entry append.
- DE18d's rules stay: admission precedes the commit's first table write; a
  foreign, wrapped or synchronous transaction refuses; the callback must
  not await other product calls (reentry refuses); a raise or a refused
  admission rolls back everything; a busy conversation refuses `busy`,
  including while a `resume()` is active after its run settled (historical:
  DE43c3 queues busy input, see the implemented rules above). The commit
  only admits: execution still needs `resume()`.
- The sync facade passes the same async callback to the loop thread
  (`DurableSyncSession.commit(callback)`); RPC has no callable and does not
  expose it.
- DE31's invocation-bound `runtime.conversation(id)` handle reuses the same
  `host_tx` under the invocation's gated commit, so there is one admission
  function and one set of rules.

Acceptance: Pi `harness-submit-in-commit.test.ts` cases through the public
surface on SQLite, a SIGKILL before and after the outer commit with a
repeated key, and the same on the sync facade.

### DE43f — tool output across modes

Delivered (acceptance in `tests/durable/test_tool_output_modes.py`, Memory
and SQLite where the store is not a product path):

- **Pi check (owner point from DE43e).** Pi 1.5 accepts a display entry
  before the first admission: `Tx.appendEntry` checks nothing about
  admissions, and `Conversation.submit` appends a `kind`/`data`-only write
  "at once, even mid-run". The binding now accepts such entries on every
  open (`product_binding.display_only`), and `host_tx.append_entry` no
  longer refuses `no_input`. The entries never reach a model request.
- **Completed view.** `CompletedSnapshot.displays` lists display-only
  entries with their committed place (`after` = messages before it);
  `CommittedEventProjection(on_display=...)` hands each to a drawer once,
  in commit order among the facts. RPC writes no event for them (the
  ordinary RPC has none).
- **RPC `bash` / `abort_bash`.** Same sandbox, deltas and response as
  `--mode rpc`; before answering, the execution is one `bashExecution`
  display entry through the host commit (also while a run executes).
  `get_messages` lists it as Pi's `bashExecution` message at its place;
  `messageCount` and `totalMessages` count it. The durable TUI draws it as a
  restored `!` command; both SDKs and the viewer return it in `displays`.
  SIGKILL while the command runs: no record, nothing runs again; SIGKILL
  after the record's commit: exactly one record (sync SDK reopen).
  The command-cut test streams a line through a FIFO and keeps the writer
  open across the host kill. Teardown closes it so the detached command
  exits even on assertion failure, then checks the workspace for survivors.
- **Run tool output.** A `bash` call printing 3000 lines is the same
  committed result in the async and sync SDK, the viewer, RPC
  (`tool_execution_end` replay and `get_messages`) and the TUI (the
  ordinary collapsed box with the `Full output:` spill file). Against the
  ordinary loop: the same details (truncation, `fullOutputPath`) and spill
  file; the model text is the ordinary text bounded once more by the
  durable projection's window (Pi durable `boundContent`), with its
  `[tool output truncated]` notice.

Waiting: the model-visible bash record (Pi sends a bash execution to the
model as text; a durable model-visible write needs busy product admission,
DE19 inbox), `!` lines in the durable TUI, Pi durable's own bash result
shape (spill as a `full_output` diagnostic, DE24). Tool progress, nested
tool output and subagent calls followed in DE43f2 (below).

#### DE43f2 — tool progress, nested and subagent calls (implemented)

Delivered in `native/durable/live_tools.py` (the slots), `completed_values.py`
(`CompletedSnapshot.tools` / `nested_tools`), `event_projection.py`
(`live=True`) and `durable_rpc.py` (the RPC writer projects live);
[user docs](../durable-rpc.md#tool-progress-nested-and-subagent-calls-de43f2).
Acceptance in `tests/durable/test_tool_live_modes.py`. Pi reference:
`harness/live.ts` (`ToolSlot`, `NestedToolSlot`, `NestedToolSummary`,
`LiveState.tools` / `nestedTools`) and example 21 at the pin. Decided in
the slice:

1. **Derived, not a new document.** Pi keeps the presentation in
   `pi.live`; native has no `pi.live` (DE24b, DE26) and keeps the same facts
   in the round document (`pi.generation.round` slots), the task rows, each
   call's `pi.tool.progress` and the caller's `pi.tool.nested-call`
   documents. The completed view derives Pi's slots from them on its read
   line and writes nothing, so no tool commit, recovery rule or pinned
   comparison changes. `scheduler.py` and `session_core.py` are unchanged.
2. **Slot status.** A model call is `pending` without a task or with a
   `pending` task (Pi: a call not started), `running` from the commit that
   starts its task (which creates its progress; also `completing`, a
   subagent call waiting for its child), `done` once its task is terminal,
   with `entry_id` when the task produced a result. A done slot has no
   progress (the document retired with the task). A progress document this
   pipy cannot read (newer or damaged) leaves the slot without progress:
   recovery fences such a call (`test_tool_recovery_live_fences.py`), and the
   view does not refuse the whole conversation for it. The slots exist from the tool-calling answer until the
   round closes, as Pi's `tools`.
3. **Nested slots.** One per nested call whose caller is not terminal, in
   task order (Pi removes a call's nested slots when it settles). Once done
   a slot has Pi's `summary` (error flag, run time, up to 500 characters of
   error text; no usage, native tool results carry none) and, native only,
   the stored `result` the caller received (RPC writes it as the end).
4. **RPC keys.** A call its task ran projects its start as its own fact,
   `tool:<task id>`, also in a replay (right before its end, which keeps
   `entry:<id>`), so a client that saw the start live skips it on
   reconnect; a result its generation wrote (an older store's call, or an
   aborted round's synthetic result) keeps both events under `entry:<id>`,
   and when this projection wrote the call's start live it writes only the
   end (review round 1; across a reconnect such a client can get the start
   twice, the only case). Nested calls: `nested:<task id>` and `nested-end:<task id>`.
   A replay of a settled call writes no nested events, as Pi's view no
   longer shows them.
5. **Updates are not facts.** `tool_execution_update` is the current
   committed progress: written when the observed progress (output,
   details) changed and something was reported, without `durableKey`
   (`ProjectedEvent.fact` false). A watch or a viewer poll coalesces
   commits, so a client sees each observed state once, not every chunk; a
   new process writes the current progress once.
6. **Waking the watch.** `CompletedWatch` also wakes on commits of
   `pi.tool.progress` and `pi.tool.nested-call` documents of its
   conversation (they carry the task's conversation).
7. **Explicit nested keys.** The ordinary nested events require
   `<parent>/<positive integer>` identities; a call made with an explicit
   key has its slot in the SDK view but no RPC events (the ordinary
   vocabulary is unchanged).
8. **Subagent calls.** The call is a slot like any other; its progress
   details hold `{"conversationId": child}` once the tool named its child
   (example 21), so RPC writes it in the update and the view in the slot.
   The child's own completed view now opens: an input entry the owning task
   wrote (`byTaskId` = the conversation's owner task, not an answer) is
   accepted. The product still does not install the extension (DE31e
   decision 53); tests run it on a plain Session.
9. **Defaults unchanged.** Only the RPC writer (and the read-only RPC, which
   shares it) projects live; the durable TUI's projection was unchanged
   here (its running rows landed in DE42t, which projects live in both
   TUI feeds), and the ordinary modes are untouched.

Acceptance (Memory and SQLite unless noted):

- a running call's slot holds its committed output and details; RPC writes
  the start (`tool:<task>`) and one unkeyed update, an unchanged state
  writes nothing, the end comes alone under `entry:<id>`, the slots are
  empty after the round, and a replay writes the same keyed records;
- a result the generation wrote for a call seen running writes only its
  end; its replay writes start and end (review round 1);
- the completed watch delivers the running slot on the progress commit;
- a nested call's slot (call ID `<call>/1`, caller, arguments, progress)
  while it runs, its summary once done while the caller waits, nothing
  after the caller settled; RPC writes the nested start, update and end
  with `parentToolCallId`;
- a subagent call (the opt-in extension on a plain Session): the slot's
  details name the child while the child's request runs, the child's view
  shows its input, the update carries the details, the result too;
- reopen of the state a running call left (Memory: the state copied while
  it runs; SQLite: the database files copied) shows the running slot with
  its progress, and a replay writes start and update;
- SIGKILL (SQLite, the hook blocks after the kill) right after the call's
  progress commit, and inside the subagent child's request: two reopens
  show the same running slot (with its output, or naming the child whose
  view holds its input); the next process reruns the replay-safe call, one
  result, start and end replayed once each under the task's key;
- `pipy durable rpc` with the product's `bash`: a command that prints and
  then sleeps writes one start, at least one unkeyed update with its
  output, then the end.

Without the change all 13 first-round cases fail (the view has no
`tools`); the two review-round cases fail without their fix.

Review (`claude-review-loop`, Opus 5.5, effort high, baseline `cc0ce586`):
round 1 found one Warning (a generation-written result after a live start
repeated the start; fixed above) and one Suggestion (the event writer's
docstring; fixed). Round 2 (baseline `6302bd9e`, the fix): CLEAN, no
findings; the loop converged.

Not covered: the durable TUI's running rows (since DE42t), subagents in the
product (a catalog for children, DE31e decision 53), a product SDK view of
a child conversation (the SDKs observe the product conversation only;
`capture(storage, child)` works below the product), background subagents
(DE31f), explicit-key nested calls in RPC events (decision 7) and nested
usage.

Work order as written:

RPC `bash` in durable mode writes its execution record through the host
commit (DE43e) so a reopened mode shows it. Nested output and structured
results need DE24, tool progress and partial rows DE25/DE26, a subagent
call DE31. Acceptance: kill an RPC process during a bash or nested call and
reopen in the sync SDK and the TUI with one result each.

### DE43g — cross-mode process acceptance

Delivered in `tests/durable/test_cross_mode_process.py` (POSIX, one
process per mode, each with the DE42 private
HOME/config/theme/sessions/writer-lock/store/effects setup). Every prompt runs one tool round (`keyed`, the unsafe tool, then
`later`) and an answer naming its prompt; each killed mode is cut by SIGKILL
while its run's `keyed` call is blocked after its effect and before its
receipt (the barrier blocks after reporting, so the cut is deterministic).

- **Forward:** the TUI admits A and is killed in A's tool call; `pipy
  durable rpc` resumes A once on startup, answers and records a `bash`
  command, lists A's run (one uncertain result) and the record once in
  `get_messages`, admits B and is killed in B's tool call; the sync SDK finishes
  B, admits C and is killed in C's tool call; the TUI reopens, finishes C,
  answers prompt D and disconnects. Its screen shows each prompt, each
  answer and the bash record once and three uncertain results.
- **Reverse:** the sync SDK admits A and is killed; RPC resumes A, records
  `bash`, is killed in B; the TUI reopens (A, the record and B on screen
  once), admits C and is killed in C's tool call; the sync SDK finishes C
  and answers D.
- **Both:** four runs, eight results, the three cut `keyed` calls each one
  uncertain error result under its original call; one invocation per
  durable call key (no repeated effect), two provider requests per run (no
  reissue: every cut follows the provider receipt), the bash record once,
  the viewer and a later writer open read the same messages and run
  nothing, and no JSONL session tree exists.

Differences from the work order as written: every mode is cut in a tool
call (the coordinator brief), so the RPC cut is B's tool call rather than
B's provider call; the provider-in-flight cut of an RPC process stays
covered by DE43b (`test_killed_rpc_process_hands_the_run_to_the_next_rpc_process`,
one provider reissue at most). Each run ends with a usable next prompt
(D). What uses DE25a: each call of a round is its own `pi.tool` task, so the
cut call settles alone and `later` runs once after it. What waits for
DE25b–d: aborting a run during its tool round from any mode (round abort,
nested abort) and the tool-round controls (DE43c's `abort` keeps refusing
`incompatible`); tool progress is in RPC's events since DE43f2, the TUI's
running rows landed in DE42t.
Defaults are unchanged: `pipy`, `pipy repl --mode rpc` and the ordinary
SDK keep the JSONL tree.

Work order as written:

One POSIX process test per platform with a private HOME, config, theme,
sessions root, store and effects database (the DE42 setup):

1. Start `pipy durable tui`, type prompt A, SIGKILL at the unsafe tool's
   effect barrier.
2. Start `pipy durable rpc` on the store: it resumes A once (one uncertain
   result, effect counts unchanged); send `prompt` B and kill the RPC process
   while B's provider call is in flight.
3. Open the store with the synchronous SDK: B finishes (one provider
   reissue at most, documented), `submit` C and `resume`.
4. Reopen the TUI: A, B and C each appear once, nothing runs again, no
   JSONL tree exists for the identity.

Every handover also runs the other way round (SDK first, TUI last).

## Owner questions

- DE43d viewer variant: decided A (coordinator, 2026-12-02).
- DE43b sequence keys: decided in the slice — an additive `durableKey`
  field on the ordinary events.
