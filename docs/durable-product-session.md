# Opt-in durable product session (DE11)

## Runtime and acceptance contract

DE11 uses the existing SQLite PathOwner, Session line and scheduler host. The
new async SDK facade owns one caller loop; it does not invoke the legacy coding
coordinator, JSONL tree, volatile queue or workflow recorder. Existing SDK and
CLI defaults remain unchanged until DE44.

Create commits one product header and an actual ownerless conversation. Exact
open never creates/imports a missing or foreign product store and never
dispatches. One accepted user entry, real generation and initial identity
pointers commit atomically. Submit admits only; explicit resume executes.
Unsupported capabilities refuse before store/admission/effects.

The scheduler gains a narrow disable-and-quiesce barrier on its existing
lifecycle guard and host. Acknowledgement means dispatch disabled and every
in-progress reservation, admitted phase, real finalizer and retirement drained.
Already-admitted work may finish while pausing. Pausing is not abort; close may
supersede it but still joins actual work. No callbacks, I/O, Future completion,
joins or reference disposal occur under that guard.

Facade control work remains strongly owned and serialized through enable,
result and final quiescence. All-store live preflight refuses work outside the
selected real root/owned graph. A retry is a new explicit authorization, stays
disabled until resume, and cannot mint a second successor from a source.
Same-nonce winner recovery has priority. Generation retry derives the exact
bound seed of the retried run and validates every audit edge and run link; it accepts no request
override or second user input. Actual preparation reads full committed ordered
history. There is no latest-row choice or second active-pointer commit.

Captured native construction inputs are private and immutable within an
instance. Unprepared reopen requires an explicit current profile; full private
target/default/material binding remains the existing first prepare commit.
Prepared/receipt recovery uses that committed envelope exactly. The optional profile
`identity` is host-only default authority: request overrides come from the existing
`request_template` snapshot and persist in V3; current identity defaults merge only
into the outbound copy after compatibility checks. They are not provider/material
or retry authority. See [native client identity](client-identity.md). Provider
pre-receipt interruption can reissue a possibly paid request. Intact recovered
unsafe tool intents now use the bounded C1 interrupted continuation below; all
historical blocked origins remain held by automatic resume. Post-receipt recovery never calls
the provider or preparer again. No exactly-once external-effect claim follows.

Cancellation detaches public waiters without dropping accepted acquisition,
control, read or invocation work. Unclaimed late resources close even after the
caller loop ends. Close starts before waiting for the control lock, stops
future observation, and waits for the actual Session/backend/lease lifetime.
Running consumer callbacks remain caller-owned. Noncooperation cannot produce
a timeout-success claim. All43 whole parity rows and the full deferred scope
remain OPEN; the bounded implementation does not close those whole obligations.

CompletedWatch deliberately filters nonterminal task changes. The facade uses a
scoped raw commit listener only to wake its caller-loop metadata waiter on
committed store changes. It registers while dispatch is paused, before enable
and result inspection, inside the strongly owned operation. One guarded pending
bit coalesces cross-thread scheduling; loop Event completion and unsubscribe
run outside that guard. A harmless store-local wake avoids decoding rich
private publications for filtering. The listener performs no
storage reads, user callbacks or mutation; the actual CompletedWatch remains
the sole rich completed projection and drain authority. Both subscriptions end
with the owned control operation. This is required to observe a pending blocked
child beneath a waiting parent; completed-only notifications cannot prove that
held outcome.

Construction API and completed replay API are distinct native facts. Mistral's
construction family `mistral` returns `mistral-conversations`; Cloudflare's
`cloudflare-workers-ai` returns `openai-completions`. Generation validates those
exact existing adapter outputs, keeps their raw replay API in the canonical
assistant/result, and keeps the construction family in saved settings. It does
not authorize another provider/model or accept arbitrary cross-family results.

A request template cannot select a caller session ID: the existing generation
prepare phase establishes its durable PROVIDER_DOC first winner. The factory
refuses a non-None template session ID before opening a store, rather than
accepting an input that that existing authority would reject during prepare.
Other admitted canonical template fields remain intact. Full P16 and the DE12
live/recovery proof obligation stay OPEN.

An admitted input has a numeric `submission_id`. An optional conversation-scoped
`request_id` (including the empty string) identifies the first submission of that
type and payload. Repeating the key returns the saved ID before the busy check,
even after reopen. A different type conflicts. Concurrent callers sharing an
admission can cancel their own waits independently. A fresh input can start a
run once the previous run has ended, with or without tools. To admit only
on a busy run, use `steer(text, request_id=...)` or
`follow_up(text, request_id=...)` on either SDK. Both commit to the DE19 inbox
and return a `DurableAdmission`. A fresh control on an idle conversation
refuses `idle`; a known input key returns its receipt. Explicit resume without a
selection selects the last admitted run; a retry needs its explicit selection
(see the DE19c section below).

Since DE44s the async product session also reads and withdraws that queue,
as the durable terminal does: `queued()` returns the bound conversation's
queued inputs in queue order as `(submission_id, "steer" | "followUp",
text)` (Pi `getSteeringMessages`/`getFollowUpMessages`), `withdraw(id)` is
Pi durable's `Submission.abort` (`aborted`: the input settles `unanswered`
with reason `aborted` and leaves the inbox in one commit; `already_placed`,
`settled` or `not_found` otherwise; the run goes on), and `streamed()`
returns the latest run's streamed partial as the Session holds it (DE26:
`("text" | "thinking", text)` runs, `()` once the attempt's outcome cleared
them). The partial is never committed history; the attempt's outcome, or
the recovery of a stored partial, commits the answer.

The first generation names the run. Its conversation document retains the first
entry, current generation and ordered input IDs after completion. The final answer,
usage, terminal generation and every placed input's `done` receipt commit together.
Opening an older DE18a keyed store adopts its validated initial tuple in one commit.
Ambiguous history refuses adoption. Older unkeyed stores retain their single input.

This store upgrade is one-way. Every admission that starts a run, keyed or
not, now writes `latest_generation` into the product header and a `pipy.run`
document. A busy input commits its submission and inbox item only; a boundary
assigns its run membership when it places the input. Opening a
DE18a keyed store rewrites its header: the adoption replaces `initial_request_id`
with `latest_generation`. Earlier pipy versions refuse a header with an unknown
key, so they cannot open a store that this version has admitted to or adopted.
As before, once a keyed input has committed, reopening that store requires a
version that recognizes the request key; DE18a stores that this version has not
yet opened still need at least DE18a. Keep a copy of a store before opening it
with this version if an older pipy must still read it.

DE19a exercises the inbox privately on the Session line. It stores queued inputs
and writes in submission ID order. A busy display-only write lands immediately
unless queued behind a reset. Withdrawing a queued item removes its position and
preserves the first unanswered reason on replay. A write with a nonempty
`edits` list is refused before any write: generation derives context edits
since DE20c, but the completed projection reads none before DE27.

DE19b consumes the inbox at the run's round endings, as Pi's
`prepareBoundary`/`applyBoundary` do. The boundary reads the newest head marker
and the inbox before the commit's first table write. It places every write in ID
order first; a write whose head lies before the active range settles
`unanswered`/`stale`. Then it places the selected users in ID order: the first or
all steers, and at the final boundary the first or all follow-ups. The host queue
modes default to `one-at-a-time` and stay private pending durable configuration; the generation captures them when a resume first opens the scheduler. Entries, placements, settlements, run documents, the new generation and
the inbox removals commit together.

- **Final boundary.** An ordinary answer settles every placed input of the run
  `done`. Selected users start a successor run in the same commit. Its new
  generation is created after their entries and names the run, and the product
  header's `latest_generation` moves to it. The run's `first` is the first entry
  that boundary placed, as Pi's `LiveRun.first`.
- **PostTools boundary.** After a tool round, selected steers join the current
  run with its run ID. Native tool rounds continue in the same generation, so
  there is no handover generation; Pi's successor generation remains a DE15/28
  obligation. The next request reads the placed entries from committed history.
- **Queued reset after tools.** A queued `head: "self"` write makes postTools a
  final boundary. The run ends without an answer: its inputs settle
  `unanswered`/`reset`, the private `pipy.live` document records `runFailure`
  (ending task, inputs, reason and the run's first entry) and the generation
  completes with the tool-calling assistant. Selected users start the successor
  in the reset's context and keep that `runFailure`; a later run that starts
  without a failure, including an ordinary admission, removes it.

DE19d ends a run without an answer on its other failure paths, as Pi's
`endRun` does, in the commit that ends the generation. Every placed input
settles `unanswered` with the reason and, when there is one, the detail; the
private `pipy.live` document records `runFailure` with the ending task, the
inputs, the reason, the detail and the run's first entry.

- **`model_error`.** A provider response that failed for good. The detail is
  the response's error text.
- **`interrupted`.** The host stopped while the model was answering and no
  retry is left. The detail names the phase and attempt.
- **`restart_limit`.** The generation was cut off the restart limit times in
  a row in its prepare, request or tools phase. The detail says how often.
- **`aborted`.** The generation's abort handler ended it.
- **`faulted`.** A generation phase or its abort handler threw or returned
  without progress. The detail is the task's error message.

For `model_error`, `interrupted` and `restart_limit` the host setting
`afterFailedRun` (Pi `HarnessSettings.afterFailedRun`, private like the queue
modes, default `keep`, captured with them when a resume first opens the
scheduler) decides the queued items in the same commit. `keep`
leaves them queued. `withdraw` settles the queued inputs `unanswered` with
reason `run_failed` and keeps queued writes. `continue` applies the final
boundary: writes are placed, the selected users start the next run, and that
run keeps the failure, also when a narrowed recovery catalog withheld the
boundary and the next `resume()` runs it. An abort, a fault and a reset leave
the queue as it is.
A run that ends unanswered makes the conversation idle, so the next `submit()`
is admitted, also in a session with tools (DE19c keeps a later retry of the
failed run out of the new run). When items are still queued, it queues the new input as a
follow-up behind them (idle, `when_busy` does not apply) and applies the final boundary, as Pi's idle admission
does: the kept items run first and the receipt has no entry or generation
until a boundary places the input. A later run that starts without a failure
removes `runFailure`.

DE19d also withdraws queued inputs on abort. A conversation abort settles the
queued inputs of every conversation in its scope `unanswered`/`aborted` in the
commit of its mark. A task abort withdraws them in the conversations below the
cancelled owner, in the scheduler's next reconcile commit while the owner is
live, and keeps the queue of the conversation that holds the owner. Queued
writes stay in both cases. Aborting a generation alone leaves the inbox.

`abort()` (DE43c4, Pi `Conversation.abort`) is that conversation abort on
the product conversation: one commit marks every live foreground task of
it (the generation, its tool calls, a live compaction) and withdraws the
queued inputs, which it returns (`AbortResult.withdrawn`); an input
submitted with `on_abort="keep"` stays queued for the next input's
boundary. The plain mark gives the generation root its cleanup
authority, also in a tool round, so its abort handler ends the run
`aborted` and closes the round with a result per call: a started call's
task settles its own result through `afterTool` (Pi's tool abort handler,
DE45c-R4): an error with code `aborted`, or `tool_unavailable` for a call
the agent does not offer, which a hook may still replace, also with a
success; its outcome keeps `reason: "interrupted"` when it may have run. A
call never started gets the generation's error result (`aborted`, or
`tool_unavailable` when unoffered), and a call whose task saved its
receipt keeps that result. `abort()` itself
executes nothing. While a `resume()` (or a compaction's drive) executes,
its scheduler runs the cleanup and `abort()` returns once that work
has physically retired, after the aborted run's result. Otherwise the mark
waits for the next `resume()`, which ends the run `aborted` without a
provider request (`resume(selection)` for a run that needs a retry
selection); an input admitted after the mark stays queued for the run
after it. With nothing live `abort()` only withdraws queued inputs (with
none, it writes nothing). Before writing it makes the checks `resume()`
makes: with live work and without a profile it refuses `profile_required`,
and with a changed tool catalog, invalid retry evidence or a changed task
version `incompatible`; while a `resume()` or compaction drive that passed
its own checks executes, its scheduler retires the marked work (nested
calls included), so the abort skips them. A
`compact()` waiting for the next `resume()` executes nothing, so `abort()`
does not wait for it. After a SIGKILL behind the mark's commit the next
`resume()` finishes the abort without a provider request.
`DurableRunResult` is unchanged; the inputs' submission records carry the
reason, and the CLI reports a completed generation whose run ended unanswered
as failed.

`configure()` (DE43c5, Pi `Conversation.configure` and the harness settings)
stores `thinking`, `steering_mode`, `follow_up_mode` (`"all"` or
`"one-at-a-time"`), `auto_compaction` and `auto_retry` in one commit to the
session document `pipy.product.settings`; `None` keeps a field, another
option refuses `incompatible`, a bad value `invalid_request`, before any
write. The settings apply while a run executes and while idle: queue modes at
the next inbox boundary (read inside that boundary's commit, also by a
reopened process or after a SIGKILL), the thinking level at the next prepare
(a prepared request keeps its own), auto-compaction at the next prepare's
threshold check (over the `settings` source's `compaction.enabled`, a
`modelOverrides` entry's `enabled` included) and
auto-retry at the next failed attempt (over the profile's retry policy).
`configure(profile=…)` with a profile for another model rebinds the store:
while every task is terminal, one commit replaces the header's selection
and request template and keeps the previous one in its `bindings` for the
runs it seeded; the session then runs with the new profile. While anything
is live it refuses `busy` without a write; a product opened without a
profile refuses `profile_required`. Afterwards the store opens only with a
profile for the new selection (`incompatible` otherwise; pipy versions
before DE43c5 refuse a rebound store), and a retry of a run from before the
change refuses `incompatible`. `configure(system_prompt=…, tool_budget=…)`
(DE44m, Pi's `instructions` and `maxTurns`) stores an ordinary start in the
same commit as the other fields (or the rebind): the template's system
prompt seeds runs from then on (a run seeded before keeps its template in
`bindings`, also on recovery; with an agent its system section renders the
run's template in every tool round) and the budget of `pipy.tool-stops` holds from the next call
decision. An equal value writes nothing. A prompt change commits under the
product's control, like a model change: a run starting meanwhile is
waited for, the change refuses `busy` without a write while the open
scheduler runs work, and after it the open scheduler is rebound to the new
header (its recovery catalog). A prompt change decided against a header a
concurrent model change has since replaced is decided again with that
model change. On a migrated store (DE41) not yet seeded a start waits
for the commit of the first admission, which seeds the imported history
(fields given later replace the waiting ones), so a store opened with
only a start stays unwritten and still reverses. A model change or the
other settings write at once (the store then no longer reverses before
its first admission), and a model change stores the waiting start with
it once its commit publishes. A migrated store
whose imported history cannot be seeded stores no start at all (it
refuses input and execution), and a model change or another setting
refuses `imported_history` with its reason before any write (DE44zk), so
the store still reverses; `imported_refusal` names that reason from the
open on. A retry of
a run seeded before a prompt change refuses `incompatible`.
`configuration()` returns the effective
`DurableConfiguration`: provider and model from the header, the stored
settings over the host's (thinking `off` when neither sets one).

A store whose latest generation failed, faulted, was aborted or orphaned
before DE19d still has an active run with placed inputs. Opening it ends that
run from the committed outcome in one commit, without applying
`afterFailedRun`; the DE18a adoption of a failed initial run does it in the
adoption commit. Only a quiescent store without retry edges whose run members
are this run's placed inputs qualifies.

Not yet covered: an orphaned generation (missing or migrated definition) and a
generation abort handler cut off the restart limit times end the task but not
the run; Pi ends it `orphaned` and `aborted`. Pi's `no_model`,
`nothing_to_answer` and `turn_limit` endings have no native path yet.

DE19c keeps an operator retry with the run it retries, across later runs.
`authorize_retry` of a run's generation, or of a retry of it, also works after
later inputs were admitted and answered. Its commit creates the retry
generation, the audit edge and the private run link (`pipy.run.retry`, keyed
by the new generation): the run ID, the source, the run's committed placement
boundary and the retry chain. The boundary is the run's newest entry: its
placed inputs and what its generation and that generation's tool tasks
appended, without what the generation placed for others at its final boundary
(writes, the next run's inputs, a queued reset). The retried request is that
run's seed. Since DE19c a run records that boundary when it ends (`end`):
its answer, its error or aborted answer, the last result of a round a queued
reset ended, or the newest committed entry when it failed without one. A run
that ended earlier falls back to its inputs and its generation's entries.

- **Context.** A linked retry's request is derived from the entries up to the
  boundary and the entries its chain (the retry generations and their tool
  tasks) appended later, as [DE20's run cut](durable-context.md#retry-runs-de19c)
  describes. An input admitted after the retried run never enters it.
- **Receipts.** A run that already ended keeps its inputs' receipts: each input
  settles once, as in Pi. The retry's outcome is an attempt on the run's
  document (`attempts`: task, `done` with the answer, or `unanswered` with
  reason and detail); `runFailure` stays. A run still active when the retry is
  authorized (a generation abort handler cut off at the limit, a retry kept
  from an older store) is handed to the retry, as Pi's `handOver` moves
  `run.taskId`: the retry's answer or failure ends it and settles its inputs.
  A retry never runs an inbox boundary.
- **Selection.** `resume()` without a selection refuses `selection_required`
  while a retry is newer than the latest run, and it does not run a deferred
  boundary past such a retry; a run admitted after every retry is selected as
  usual. CLI text output prints the selected task's own committed answer,
  not the newest one in the conversation.
- **Validation (S6).** Every generation edge must carry a link whose run seed is
  the retried request, whose source and chain repeat the source's link and
  whose boundary is recomputed from the committed run, and every link must
  belong to an audit edge. Missing or conflicting evidence refuses
  `incompatible` on resume, retry and admission. Opening a store with retries
  from before DE19c links them to the initial run once, in a commit after the
  open validation (only that path accepts an unlinked edge); such a store must
  still have the initial run as its latest run. When the evidence does not
  validate, that link commit writes nothing and opening still succeeds, so the
  store stays inspectable while resume, retry and admission refuse. A repair
  that open validation makes first (adopting a DE18a initial tuple, settling
  a stranded latest run) still needs valid evidence, as before DE19c, and
  refuses the open otherwise. Opening settles a stranded
  latest run unless a retry of that run exists.
- **Projection.** The completed snapshot lists every product generation's run
  (`CompletedSnapshot.runs`; a retry's authorization updates an open watch),
  and the event projection projects a retry as a new loop run over the
  retried run's input, keyed `attempt:<task id>`.

Explicit `resume()` without a selection follows the successor runs that its
boundaries start and returns the last one's result. That includes a run a
concurrent `compact()` summary starts by draining items a failed run kept
(DE43c3), also one that already ended before the resume paused its
scheduler: the result's `task_id` names the run it describes, which can be
newer than the run the resume started with. A held terminate round and
a retry successor leave the inbox untouched (DE25, DE19c: a retry never runs a
boundary). So does a recovery resume whose tool catalog differs from
the saved one: it must not seed a successor with the saved tools. When the
latest run has answered with items still queued, the next `resume()` without a
selection and with the saved catalog first commits that deferred final boundary,
as Pi's idle admission does, and then runs the successor. After a failed run
this happens only under `continue`, for a boundary the failure commit withheld. A boundary run's
tools can be adjudicated like the initial run's, and a same-nonce replay finds
the run through its persisted run document after later runs start.

The provider request uses the active context: the newest head marker and the
entries from its head on. The completed projection is the whole transcript and
keeps the entries before a reset. Both read application entries: an entry
without model messages contributes nothing, and a single model message projects
with `application=True`. A tool result whose call lies before the active range
is dropped from the request, as Pi's `orderToolResults` drops unmatched
results. Admission accepts writes with an application kind and at most one
user model message or assistant message without tool calls, Pi's `pi.reset`
write (`head: "self"`, no model or exactly one user message; [reset](durable-forks.md),
DE30a), and queued input as text. A numeric head must name a committed `pi.user` entry visible from the
conversation (in a fork also an inherited one, DE30c), so a range opens with a
user message. A boundary settles an item queued earlier
in another shape `unanswered` with reason `not_supported` before it selects
users, so such an item takes no slot and such a reset does not end the run. The
event projection also refuses a run that a queued reset ended, and CLI final
text skips application messages. DE43c2 projects plain inputs placed at boundaries using their committed
run membership. After tools a steer opens the next turn. At a final boundary
the first selected user opens the successor and additional inputs join the
same turn. Application messages and inputs without sufficient attribution
still refuse projection. CLI JSON marks a placed application entry
with `"application": true`. A run that a queued reset ended without a successor
still completes its generation with the tool-calling assistant, as Pi does; CLI
presentation of that ending remains open.

DE18d shares one admission between `submit()`, `submit_continue()` and an
internal admission inside the caller's own `acommit()` transaction (Pi
`submit(tx, draft)`). The in-commit form accepts only an exact async
transaction of the product's Session, and only before that commit's first
table write, another admission's included; two admissions awaited
concurrently on one transaction are refused the same way. Otherwise it raises
before it reads or writes, even for a submission without a request ID, and
the callback may catch that refusal. An admission that fails after its first
table write, a cancellation included, refuses the whole commit even if the
callback catches the failure, and so does a callback that returns while its
admission still runs. Once the run has settled, while its `resume()` or a pending `compact()` still
owns execution, the in-commit form refuses a new input (`already_admitted`)
or continue (`busy`) after request-ID deduplication, since that owner would
otherwise run it. The admission is
stored or lost with the caller's commit: a callback that raises after it, or
a cut before COMMIT, leaves no entry, submission, run document or header
change. It only writes: a run the commit starts needs an explicit `resume()`, while an input it queues on a run an unselected `resume()` or a compaction drive executes is placed by that owner. An explicitly selected retry (`resume(selection)`) runs no boundary (DE19c), so an input queued beside it stays queued; a bare `resume()` refuses `selection_required` while that retry is the newest generation, also after it ended, so a fresh input or `submit_continue()` starts a newer run with the queued items for `resume()` to execute. A
request ID is looked up first, so a repeat returns the saved receipt before
any busy or idle refusal, and a different type conflicts. Busy input queues as a follow-up by default, including before the first
resume. Set `when_busy="steer"` for placement after tools or at the final
boundary, or `when_busy="reject"` for a `busy` refusal. `when_idle="reject"` refuses an idle
conversation with `idle` before any write. Behind items a failed run kept, an
input takes DE19d's path in the same admission: it is queued and a final
boundary places the kept items first, also when they were kept behind a
continue that ran before any input set the initial binding. Since DE19c a
session with tools admits there too, and its next input after an answer:
each run keeps its own request and retries. With no admission ahead and
nothing executing, `submit()` queues for the product control before its first
await, so a `resume()` called after it runs the admitted input. Hosts reach the in-commit
form through the public host commit (DE43e, below); a task's conversation
handle (DE31b) reuses its shared admission for an idle product
conversation, with the same in-commit rules, and queues busy input as Pi
does ([conversation handles](durable-conversation-handles.md)). Ordinary
admissions run in call order (DE43c3): each waits for the one before it, then
meets the run on the Session line as Pi's admission does. A known key replays
and an active run queues the input, also on a run an idle `compact()` drives.
While a `resume()` or an idle `compact()` executes, an idle result waits for it
and admits afterwards; a continue during a `resume()` stays `busy`. Beside a
`reset()` or another operation that executes nothing, an admission queues on
the product control at once, so a `resume()` called after it runs it. A fresh
start admitted while a `compact()` called during a `resume()` is still pending
is never run by that compaction: it drives only once the latest run is
inactive and otherwise waits for the next explicit `resume()`. A
concurrent input is never refused `busy` for another admission in flight (DE18a
answered `busy` at once).

### Host commit (DE43e)

`await product.commit(callback)` is Pi's `harness.commit` for a host: it runs
`callback(host_tx)` inside one `acommit()` on the product's Session line and
returns the callback's value once that commit is durable. A synchronous
callback's value is returned as is; an awaitable is awaited. `host_tx`
(`DurableHostTransaction`) is narrow:

| Method | Meaning |
| --- | --- |
| `await host_tx.submit(content, request_id=None, when_idle=None, when_busy=None, on_abort=None)` | The DE18d in-commit admission of an input, with every rule above. |
| `await host_tx.submit_continue(request_id=None)` | The in-commit admission of a continue. |
| `await host_tx.document(name)` | The mutable `host.<name>` document of the product conversation, a JSON object (empty until written). The first acquisition creates it. `name` is 1-128 ASCII letters, digits, `_`, `.` or `-`, not starting with `.` or `-`. |
| `await host_tx.append_entry(kind, data=...)` | A display-only entry (no model message) of the host's own `kind` (not `pi.` or `pipy.`), returning its entry ID. The model's context does not include it; the completed view returns it under `displays`. |

The rules are DE18d's: an admission precedes the commit's first table write
(an entry appended earlier, or an earlier admission, refuses
`invalid_request`, Pi `ReadAfterWrite`); a refusal before any write may be
caught by the callback. A busy input follows its queue policy and a busy
continue refuses `busy`. As above, a finishing resume fences a new idle run;
request-ID deduplication runs first. A document write may precede the
admission. As in Pi 1.5 (`Tx.appendEntry` has no admission check), a
display-only entry may precede the conversation's first admission; the
product binding accepts such entries on every later open because they carry
no model message, head, edit or task owner (DE43f). A callback that raises stores
nothing, and its own exception reaches the caller unchanged; a commit refused
for another reason raises a `DurableProductError` (a callback that returns
while its admission still runs: `invalid_request`; an admission that failed
after its first write, or a storage failure: `unavailable`). `host_tx` is
valid only while its callback runs; later calls refuse `invalid_request`.
The completed view lists display-only entries under
`CompletedSnapshot.displays` (`entry_id`, `commit_seq`, `kind`, `data`,
`after`: the number of messages before it in committed order), never among
its `messages`; `tools` and `nested_tools` hold the running tool round
(DE43f2, [Durable JSON/RPC](durable-rpc.md#tool-progress-nested-and-subagent-calls-de43f2)); the committed event projection hands them to an
`on_display` callback once each, as the TUI draws recorded bash executions.
The callback, and any task it starts while it runs, must not call the same
product session: such a call refuses `reentrant` (it would wait for its own
commit). Host writes alone commit also while a run executes. The commit only
admits: a run it starts still needs `resume()`; an input it queues on an
active run is placed and answered by the unselected `resume()` or
compaction drive already executing that run (beside a selected retry it
stays queued until a fresh input or `submit_continue()` starts a newer run
for `resume()`). A cut on either side of the outer
COMMIT, also a SIGKILL on SQLite, leaves either nothing or the whole commit,
and a repeated key then returns the one stored submission.
`DurableSyncSession.commit(callback)` runs the same async callback on the
facade's loop thread; a blocking call of the facade from it refuses
`reentrant`. `pipy durable rpc` has no callable and does not expose it.
Pi's write submissions and telemetry spans have no counterpart (a task's
conversation handle is the task runtime's, DE31), and the transaction offers no other table or document
access.

A continue (`submit_continue()`) starts a run on the context as it is. It is
admitted only while the conversation is idle (`busy` otherwise). A final
boundary first places items an earlier run left queued, which join the
continue's run ahead of it; the continue adds no entry and its record has no
`entry`. Steers a later postTools boundary places follow it in the run. The
run opens at the failed run's first entry when `runFailure` names the latest
run, else at the first entry the boundary placed. A
continue may be the conversation's first submission: the header then records
only `latest_generation`, and the run's generation is seeded with the
template. A later input on an idle conversation sets the initial binding. An
older unkeyed store admits a continue once its generation has ended.
When the generation prepares, a context whose last replayed message
(stopped turns are not replayed) is not a user message or tool result has
nothing to answer: the run ends without a provider request, its inputs settle
`unanswered`/`nothing_to_answer`, `runFailure` records it and the generation
fails with that reason. This also covers an empty conversation, which
previously faulted the generation. The run ends through DE19d's failed-run
path in that commit, so `afterFailedRun` applies as for a model error: `keep`
leaves queued items, `withdraw` settles queued inputs `run_failed`, and
`continue` places them with a final boundary and starts the successor, which
keeps the failure.

After a model error (or another failure the policy decides) the conversation
is idle, so `submit_continue()` follows DE19d's policy: under `keep` the
continue's final boundary places the kept items ahead of it, under `withdraw`
nothing is left queued and the continue's run reopens the failed run's
inputs' context, and under `continue` a successor already runs, so the
continue is `busy`. Stopped turns are not replayed, so the failed input is
still owed an answer and the provider is called.

## Public API and boundaries

The factories and `DurableProductSession`, `DurableHostTransaction`,
`DurableProviderProfile`, `DurableAdmission`, `DurableSubmission`, `SubmissionRecord`, `DurableAdjudication`, `DurableRunSelection`, `DurableRunResult`,
`DurableProductError` and `UnsupportedDurableCapability` are exported from
`pipy_harness.sdk`. All methods belong to the acquiring asyncio loop.

| Operation | Committed meaning |
| --- | --- |
| `await create_durable_product_session(path, workspace=..., profile=...)` | Create one empty product header and actual ownerless conversation together. |
| `await open_durable_product_session(path, workspace=..., profile=None, selection=None)` | Open the existing product store, including an empty one. Adopt a validated DE18a key when present. Refuse `busy` while another owner holds the store. |
| `await product.submit(text_or_user_message, request_id=None, when_idle=None, when_busy=None, on_abort=None)` | Start an idle run or queue input in the active conversation. Return the numeric admission receipt. Behind items a failed run kept, commit the input queued and the final boundary together; the receipt then has no entry or generation until a boundary places it. `when_idle="reject"` refuses an idle conversation with `idle` before any write. |
| `await product.submit_continue(request_id=None)` | In an idle conversation, place kept queued items and start a run with them and the continue, adding no entry. Return its receipt (`entry_id` is `None`). `busy` while a run is active. |
| `await product.commit(callback)` | Run `callback(host_tx)` in one commit: in-commit admission, `host.` documents and display-only entries together ([host commit](#host-commit-de43e)). |
| `await product.get_submission(id)` | Return the conversation's handle, or `None` if absent. |
| `await handle.status()` / `await product.submission_status(id)` | Read the current immutable `SubmissionRecord`. Use `.to_tree()` for an owned copy. |
| `await handle.wait()` / `await product.wait_submission(id)` | Return the first stored `done` or `unanswered` record. Pending waits reject on Session close. Cancellation detaches one waiter. |
| `await product.resume(selection=None)` | Join active same-selection work or request fresh execution until selected terminal outcome or positively proven hold; disable/quiesce before releasing the control lease. Without a selection, return the newest run it executed (a successor, or a run a concurrent compaction summary started); its `task_id` says which. |
| `await product.inspect(task_id=None)` | Existing DE10 closed live metadata or one same-conversation task, with material still not_checked. |
| `await product.observe_completed()` | Actual DE09 completed replacement watch; no accumulator or durable replay cursor. |
| `await product.authorize_retry(task_id, nonce=...)` | A new DE10 attempt under the paused control lease. Same nonce recovers its winner; a fresh sibling generation refuses. No request override is accepted. A generation retry stores its run link in the audit commit and may follow later runs (DE19c). |
| `await product.adjudicate_interrupted(task_id, nonce=...)` | Explicit same-attempt historical decision; preserve a valid receipt or commit an uncertain interruption, then acknowledge only the decision. Resume remains separate. |
| `await product.verify_blocked(task_id, nonce=..., witness=None)` | A supported stored receipt yields `receipt`. For an intent-less leaf with an absent or default-empty receipt, supply a local journal or effect-ledger export path to establish `not_applied` or `applied`. Replay uses the same nonce and evidence. Resume settles the original child. |
| `await product.close()` / `async with` | Seal, stop future watch admission and await actual ownership, then report native close failure under the rules below. |

Waiting is passive. Run `resume()` concurrently when the input still needs
execution. Synchronous host commit notifications finish before the wait resumes.
After reopening, acquire a new handle with the saved submission ID.
An unknown or foreign ID gives `not_found` on direct status and wait calls.

A held result can carry waiting parent metadata with a blocked child; use
`inspect()` for that child's closed reason. When a later paged read discovers a
positive hold, resume recaptures the selected parent's metadata before returning,
so its derived terminate reason includes that committed hold. A blocked child's
reason is never copied onto a parent whose own reason is None. These are separate
guarded captures, not an atomic multi-page snapshot. Ordinary waiting/idle is
never reported as terminal completion. Nonfinal terminate leaves later work pending;
final/only terminate remains pending blocked. No policy rewrite is performed.

Generation retry derives the exact bound seed of the retried run and requires
an explicit `DurableRunSelection(new_task_id, resolution_nonce)` for a retried
root. Every ancestor winner is validated back to that run's generation,
including progressed descendants (DE19c). There is no latest-row selection;
only an active run's control moves to its retry, as Pi's `handOver` does.
Tool retry remains within the actual original root of any product run and
replaces its real slot.
Terminal fast paths still refuse live owned children/conversations.

Profiles capture the existing finite native construction inputs, not an arbitrary
ProviderPort or provider factory. Spec/config/environment/options/pricing are
owned before suspension; the existing auth/material owner reconstructs execution.
All admitted native families remain supported, including their actual replay API
identities. An injected HTTP client is an explicit host transport boundary.

Abort/reconfiguration and MCP/codemode injection
are not admitted (reset, handoff, fork, clone and the tree are, since DE30f:
[forks and reset](durable-forks.md#product-surface-de30f); `steer`,
`follow_up` and a busy `submit()` queue on the active run since DE43c2/DE43c3);
extension registries enter only as an agent source
([DE25c1](#agent-source-de25c1)). An idle input is queued only behind items a failed run kept. Unknown options and unsupported control methods use fixed,
payload-free refusals. The legacy synchronous SDK retains its existing behavior.
Compaction is admitted since DE29h: `compact(instructions)` and the
`settings` option (default: Pi's policy with `enabled: false`); see
[Durable compaction](durable-compaction.md#product-sessions-de29h).

`create_durable_sync_session` / `open_durable_sync_session` (DE43a) wrap
these factories for synchronous callers: one private loop thread owns the
product session and each `DurableSyncSession` method blocks on the matching
coroutine there. They add no state, queue or second writer, so every rule
above holds unchanged; a call on that loop thread refuses `reentrant`, and
after `close()` every call refuses `closed`. See the
[SDK guide](sdk.md#opt-in-synchronous-durable-session).

## Agent source (DE25c1)

Both factories (and the sync variants) take `agent=AgentSource(registry,
settings=...)`. It is captured like the profile and never
stored; anything else refuses `UnsupportedDurableCapability` before a
store exists. With an agent source the product's scheduler runs with it
(its registry supplies the extension tasks) and the generation reads the
conversation's `pi.agent` (DE21c): its sections become `pi.system`
entries, which `completed()` does not project as messages, and the request
offers the agent's tools in the agent's order, limited to the tools the
store's catalog saved with the same declaration. A registry tool outside
the catalog is never offered (product tools execute only through the
catalog). After a narrowed recovery resume the agent offers only what the
current catalog still supports. `maxTurns` ends a run `turn_limit` under
`afterFailedRun`.

An answer, or a round whose every result terminates, whose agent selects
`afterRun` holds its run (Pi `holdRun`): the run's inputs settle `done`
with the answer in that commit, the run's `pipy.run` document stays active
with `afterRun` (and records `end`), and nothing queued is placed, so the
conversation stays busy. The commit that ends the generation after the
hooks' tasks applies the final boundary and starts the next run with what
it selects; `resume()` follows it as usual. A held run ended by the restart
limit, an abort or a fault ends without the boundary and without
`runFailure`; its inputs stay `done`. A reopened product resumes a held run
from its stored phase and never asks the hooks again once their tasks
exist; `inspect()` knows the registry's task kinds.

A held run is busy (DE25c2, Pi): `submit()` queues its input,
`when_busy="reject"` refuses `busy`, and
`submit_continue()` refuses `busy`; items queued on the inbox meanwhile
(steers and follow-ups alike) wait for the final boundary and start the
next run, a queued write is placed by that boundary, and a display-only
write lands at once. A linked retry generation that a run was handed to
(DE19c, Pi `handOver`) holds that run like its own generation: the inputs
settle `done`, the answer is recorded as the retry's attempt, and the run
ends after the tasks, also after a reopen, without a boundary (a retry's
ending leaves the inbox, DE19c). A fault ending of a held run, the owner's
or a retry's, ends it without `runFailure`; the inputs stay `done` and the
queue stays. An `onYield` continuation (see [Hooks](durable-hooks.md#continuations-onyield-de25c2))
continues a product run in the same generation and run; its user message
is part of the run's `completed()` messages.

`resume()` treats a task marked for abort (`abort_requested`) as settling,
not held: a resume that checks between the mark and the abort keeps waiting
for the run's outcome (coordinator decision 2026-12-03). See the
[DE25c design](specs/2026-12-02-durable-de25-slices.md#de25c-design-agent-tools-and-the-recovery-catalog-in-product-runs).

## Evidence and deferred ownership

`test_product_session`, `test_product_faults`, `test_product_lifecycle`,
`test_product_process`, `test_product_profiles`, `test_product_values`,
`test_product_fences` and `test_scheduler_pause` exercise actual public SQLite
flows and the relevant Memory scheduler primitives. Process cuts include input
commit/ACK, provider in-flight/response/receipt, assistant admission, tool intent/
effect/receipt and final outcome; independent fake SQLite effect ledgers retain
paid-reissue uncertainty and explicit new unsafe authorization. Fresh-process
lease probes hold actual acquisition/read/provider/finalizer work through
cancelled waiters and caller-loop teardown. These are process-death/fake-wire
proofs, not power-loss or live-provider acceptance.

The source-closed `product-session-v1` comparison uses actual pinned public
Harness/Conversation admission, completion, usage and empty/terminal reopen.
Its provider stream and tools are explicit fake boundaries; real pi-ai
calculateCost and built-in settlement stay intact. A neutral fresh-process SQL
observer proves committed birth facts before acknowledgement in both fixtures.
Native-only controls separately check explicit resume, one input, derived retry,
closed DTOs, quiescence and physical ownership. They are not Pi API/thread
parity. Raw exact observations remain retained; common numeric projection does
not change native arena type/sign/presence.

[CLI/bounded live acceptance and the P16 comparison](durable-headless.md) are
provided by DE12, with explicit current-model/protected-target differences and
whole-P16 scope retained. Unsafe
interrupted-error continuation remains DE13; full version/ownership/cleanup
DE14–16, retries/deferred DE17, submissions DE18/19, context/hooks/extensions/
nested/modes/partials DE20–26, full views/history/retention DE27/28, compaction
DE29 and product/default adoption DE41–44. Pi successor-generation versus native
same-parent tool continuation remains a DE15/28 obligation. Quadratic saved
request-history and per-watch publication work retain DE27/28/41's measured
budget/refactor obligations before defaults/full-feature completion. All43 whole
P rows remain OPEN. Independent CODE CLEAN, full checks, relevant supported
platforms, strict/rendered docs and two fresh complete20phase chains gate delivery.


The default request template has an empty system prompt and loads no workspace
context or files automatically, even when the fixed native built-ins are
advertised. It is a bare model/tool session, not the normal coding-session
prompt loader. Supply an explicit canonical `request_template` with the
host-authorized system prompt/context and the exact advertised tool catalog
when those are required; its user/history fields remain empty until admission.

`inspect()` is a bounded metadata page. Pass its `next` cursor back as
`inspect(cursor=page.next, limit=128)` until `next` is None; an empty page can
still have a continuation because terminal rows are filtered after storage
paging. Task-specific inspection does not accept paging. Explicit resume itself
follows every page when determining a child's committed hold. Cursors belong
to the existing same-store guarded read API, not a durable watch replay cursor.
Invalid task IDs use fixed `DurableProductError("invalid_request")` before reads.


## Noninvoking recovered-tool resume (DE13c1)

Resume performs the closed C1 admission read before opening its scheduler. With
an unchanged tool catalog, exact saved/current safe replay remains possible.
Changed or missing capabilities are accepted only when every unresolved tool
can settle without invocation from intact execute authority or a valid receipt,
or ends at the restart limit without running again (R15-2b).
Pre-intent children, persisted old provider requests and a safe invocation still
needed anywhere in the round refuse before graph writes. That includes an
unchanged safe tool when an unrelated capability was removed, and a nested call
that was running below a parked tool call or below one that had just woken. The
parked or woken call itself is no such invocation: it resolves the tool anew, or
ends without it. A tool may create a conversation of its own, and the session
opens and goes on with it, also after a crash; but a product session refuses
every submission to it, an input as well as a write (`not_supported`), so it
stays empty. A store in which another conversation holds entries or tasks is
refused (`foreign_live_task`): tools that start subagents belong on the SDK's
own scheduler. The limit counts
the restart that opening the scheduler adds to a cold running child. A count the
ending could not record, before or after that restart, is no limit ending: such
a child keeps its existing classification, so a valid receipt still settles
first. Provider profile,
material and transport compatibility remain independent requirements.

The run owns one immutable saved/current catalog value and fresh bound native
drivers. It never swaps a running scheduler's definitions or rewrites the saved
catalog. The immutable binding excludes only `initial_entry` and
`initial_generation`, which normal first submission fills in; all other header
fields stay bound, and the complete header/initial graph still undergoes product
validation. A rejected retry before submission cannot poison later admission.
For a nonterminal run, a missing profile still reports `profile_required` before
live-graph/catalog preflight; terminal reuse remains profile-free.
At the actual tool-round transaction, the next request retains saved
offered members in order only where their current declarations/descriptors are
unchanged. A same-catalog request keeps the normal serialization path. Repeated
resume cannot change the binding of an already owned scheduler.

A valid committed receipt wins unchanged, including its saved counters. Without
a receipt, recovery validates current restart metadata before dispatch and again
on the receipt transaction. Historical blocked states and their receipts remain
held; existing operator retry guards are not broadened. See the
[C1 contract](specs/2026-10-27-de13c1-interrupted-continuation-plan.md) for the
physical cuts, mixed-catalog and counter precedence acceptance boundaries.


## Explicit historical decisions (DE13c2)

[Historical adjudication](durable-adjudication.md) adds a separate same-attempt
operation. Its private audit and receipt/task transition commit atomically on
the existing Session line. Fresh matching-profile admission, fixed refusal codes,
auth-free same-nonce replay and later explicit resume are distinct operations.
Existing retry remains NEW-attempt authorization with its unchanged receipt fence.
A post-decision fault or abort can leave a replayable decision without a completed
answer; `DurableAdjudication` never claims task completion.


## Restart limits (DE14a, R15-2)

The [restart limit](durable-restart-parking.md) is an immutable per-owner
default-five ceiling with allowlisted inspection metadata. Nothing parks: at the
limit the run's built-in tool and generation tasks end themselves
([built-in endings](durable-restart-parking.md#built-in-restart-limit-endings-r15-2b)),
so `resume()` returns the run's terminal outcome instead of `held`, and a valid
receipt settles unchanged. A generic task at the limit ends `faulted` when the
scheduler reserves it (R15-2c). A product opened with a higher `restart_limit`
lets a task that has not ended yet run again; it does not revive an ended one.
Release 1.5 removed `retryTask()`. R15-1b withdrew the pinned
`task-product-retry-enable-v1` comparison, and bridge slice R15-2a removed
`retry_task`, `DurableTaskRetry`, the `continuation_failed` error code and the
`pipy durable retry-task` command. New-attempt authorization (`authorize_retry`)
is a separate operation and stays. Product live settings and broader
migration/ownership behavior remain deferred.
The private scheduler setter is not a Product API; calling it through an internal
scheduler is unsupported and does not change the Product constructor policy.

## Run ownership and close errors

All Product mutation admission uses the acquiring caller loop and one serialized
control lease. Queued submit/C1/C2 calls recheck the closing gate before
callbacks or writes. Resume during active same-selection work joins that
operation; a different selection refuses `selection_required`. Cancelling a
resume waiter does not cancel the owned operation, and a resume after it settled
performs a fresh run and preflight rather than a cached result lookup.

Close always retires actual native/provider/tool/watch/backend ownership first.
Repeated close waits use the same close task and preserve its native error;
canceling a close waiter cannot cancel cleanup. `async with` waits for that
close even when its own waiter is cancelled, then delivers the cancellation.
Actual native close failure keeps its fatal priority over body errors. No raw
exception payload enters a DTO or CLI report. No public operation handle,
completed-result cache or persistent failure state is added.

Completed-watch capture and delivery register ownership before eager task bodies
can finish; lazy bodies avoid pre-start cancellation leaks. An in-flight drain
stopped by the Product's actual close request ends its run with `closed`; a
listener, capture or loop failure keeps its own refusal even when close races
it, and native Session failure remains authoritative.

The private operation's payload-free close-request marker is written only on the
checked caller loop after the real Session close request returns and before a
yield. Failure classification reads that marker on the same loop together with
the owned close task and current native failure authority. It is neither public
state nor a persisted healthy/failure cache.
