# DE18/DE19 — from one accepted input to a recoverable inbox

Target: Pi durable `v1.5.0` (`f9a26365568127461c47a07a37dcb42c140a3ac5`).
DE18b commits the input, identified submission and run membership together. The DE11 retry audit proves successor edges only for that
seed. S6 refuses ambiguous generations. These restrictions determine where to cut
the work. The product keeps explicit resume throughout the bridge.
[Milestone B](2026-10-19-durable-execution-plan.md#milestone-b-complete-scheduling-queues-policies-and-observation)
· [S6 evidence](../durable-loop-integration-design.md) · [Session line](../durable-task-runtime.md)

## Work orders

DE18a ships with this plan. DE18b–d, DE19a/b, the operator-retry path in DE19c and ordinary
failure policy in DE19d can follow their named prerequisites on the existing Session line
while DE16k–n and DE17 are open. Conversation abort and restart abandonment require DE16.
Recovery of in-flight provider attempts requires DE17. Full Milestone B acceptance retains
both dependencies.

Paths below are relative to `src/pipy_harness/native/durable/` unless qualified. Pi
references name files under `packages/durable/{src/harness,test}/` at the pin. For each
cut, use a fresh Session over the last committed Memory image and independent SQLite
reopen. Cut the SQLite writer on both sides of COMMIT and check integrity and lease
reacquisition. Count durable IDs, entries, provider starts and sequence changes. A repeated
reopen with dispatch disabled must have the same observations. Memory models a lost owner
or acknowledgement within one process.

### DE18a — replay the initial SDK admission by request ID (implemented here)

Depends on DE11 and its atomic header/entry/task commit. Add keyword-only `request_id` to
`DurableProductSession.submit`. Store the optional string in the same header update as the
initial pointers. The identity domain is the header's conversation and the UTF-16 request
key (empty string included). An old header or an unkeyed first submit has no replay key.
Return the original admission tuple for the same key even with different content or after
terminal completion. A different key still represents a second input. Identical concurrent
callers can await the same admission. Cancellation of one caller leaves the operation
owned. This receipt covers admission only. DE18b supplies Pi submission IDs and lifecycle
records.

Files: `pipy_harness/durable_product_api.py` (under `src/`), `product_binding.py`,
`recovery_catalog.py`, SDK docs and `tests/durable/test_initial_submission_identity.py`. Pi
trace: `submissions.ts#admitSubmission`, `harness-submissions.test.ts` (“deduplicates
request IDs per conversation before any write”, “reacquires a submission after reopen and
settles it durably”). Compare the request winner and absence of a second write/run. The Pi
handle also supports wait and settlement. Test the pending writer, pre-store refusal,
stored/unacknowledged, and terminal reopen on both backends. Verify one entry and one
generation after replay, zero writes on a hit, separate conversation scope, and no provider
call until resume.

### DE18b — create and settle identified submissions (implemented)

Use the existing submission table, `submission_by_request`, `create_submission`,
`place_submission` and `settle_submission`. Move keyed admission onto the conversation
request index. Create the placed input, entry, first generation and run membership in one
commit. Use the first generation ID as the immutable native run ID. Keep the ordered placed
submission IDs, first entry and current generation with the run. Preserve each generation's
run ID after live state clears. A same-type duplicate returns its existing ID in any status
before idle/busy rejection. A different type conflicts. No key means a fresh admission.
Adopt an old DE18a key only from the validated initial tuple. Preserve old unkeyed stores
and refuse ambiguous history. An ordinary answer settles each of that run's placed inputs.

Files: new `submissions.py`, `records.py`, `tx.py`, `session_core.py`, `generation.py`,
product API and `tests/durable/test_submission_admission.py`. Pi:
`submissions.ts#admitSubmission`, `generation.ts#startRun`, `live.ts#endRun`,
`harness-submissions.test.ts`. On Memory and SQLite race two clients, then retry after lost
ack. Compare IDs, one generation and original payload. Cut before/after answer commit: the
answer and all placed inputs' receipts become visible together. Simple completions can ship
now. Interrupted attempts follow DE17.

### DE18c — observe status and wait (implemented)

Expose get/status/wait using DE16g's atomic Session-line read/register pattern. Cancelling
one waiter detaches its listeners. Pending waits reject on Session close. Files:
`submissions.py`, `session_core.py`, product API and
`tests/durable/test_submission_wait.py`. Pi: `submissions.ts#Submissions.wait`,
`harness-submissions.test.ts` (“cancels only a wait”, “resumes a wait only once
observeCommits() observers saw the commit”). Register two waiters, cancel one before and
after attachment, and race close and settlement. On each store cut before answer storage or
between storage and notification. Reopen finds the pending or exact terminal receipt,
respectively. A surviving waiter observes completion after host commit observers.

### DE19a — enqueue and withdraw in ID order (implemented privately)

Persist one conversation-scoped `pi.inbox` document (latest, fork initial) with ordered
items containing submission ID, mode and payload. On the Session line create the queued row
and append its item together. Exercise this privately until DE19b can consume accepted work
through the product. DE19b must also handle application entries in product history
and completed projection before enabling these writes there. Duplicate lookup precedes queue policy. A display-only write lands
immediately unless a queued reset requires placement behind it. A model, head or edit write appends immediately when idle with an empty
inbox. Settle it done in that commit, or unanswered/stale if its head predates the
active range. A nonempty inbox preserves its order until the DE19b boundary. Withdraw removes one queued item positionally and settles it unanswered/aborted.
Retain the already_placed and settled responses.

Files: new `inbox.py`, `submissions.py`, `tests/durable/test_submission_inbox.py`. Pi:
`inbox.ts#removeInboxItem`, `harness-inbox.test.ts` (“returns a queued submission for its
repeated request ID without a second item”, “withdraws a middle item with one positional
removal”), `harness-input-entries.test.ts`. Cut enqueue and withdrawal before store and
after store/before ack on each backend. Race A, duplicate A, B and withdrawal. After
reopen, match item IDs and payloads to queued rows in order. Withdrawing twice preserves
the first reason and leaves B. No queued row has started an extra generation.

**DE18b/c and DE19a comparison.** At the pin, the 59 upstream cases in
`harness-submissions.test.ts`, `harness-inbox.test.ts` and
`harness-input-entries.test.ts` pass. The native tests compare the same-key
winner, one generation, the ordinary answer shared by placed inputs, host
notification before wait delivery, ordered inbox items, positional withdrawal,
and the saved kind/data of a queued application entry. Memory tests reopen the
last committed image. SQLite tests kill the writer on both sides of COMMIT and
reopen twice. Native admission and waiting require explicit resume for progress.
Product delivery of queued items and projection of application entries remain DE19b.

### DE19b — consume the postTools and final boundaries (implemented)

Read head, queue modes and ordered inbox before table writes. Select every write and
one/all steer, plus one/all follow-up at final. A queued reset makes postTools final. Place
writes first, updating the active head and settling stale heads, then the selected users in
ID order, preserving the remainder. At postTools append steers to this run and link the
handover generation to its existing run ID. A queued reset after tools instead ends the old
run unanswered/reset. Preserve its runFailure (ending task, input IDs, reason and optional
first/detail) through the same commit that starts any selected users in the new context. At
an ordinary final boundary the answer settles the old run. Selected users start a new run
identified by its own initial generation. Commit entries, placements, membership/task
changes and removals together. Keep native product admission gated to supported round
endings.

Files: `inbox.py`, `generation.py`, `tests/durable/test_inbox_boundaries.py`. Pi:
`inbox.ts#prepareBoundary/applyBoundary`, `harness-inbox.test.ts` (“places every follow-up
in one successor run”, “makes a head write stale behind a reset”, “ends the run at a queued
reset after tools”). Compare the entry/ID trace for interleaved writes, two steers and two
follow-ups in all four queue-mode combinations. On both stores cut either side of
placement, replay twice, and compare the selected entries, remaining inbox, the old inputs'
settlement and runFailure at reset, and the new run ID. Handoff and after-run variants also
need DE25 and DE22 respectively (U43/44).

**DE19b delivery.** `test_inbox_boundaries.py` mirrors Pi's `applyBoundary`
selection in all four queue-mode combinations and compares the entry trace,
each successor run's inputs, first entry and run ID, and the second request's
history. A postTools test keeps selected steers in the run; a reset test checks
the stale head, the `reset` settlement, `runFailure` and the reset-context
request. Memory and SQLite cuts on either side of the placement commit reopen
twice with dispatch disabled, then replay to the uncut trace without a second
provider request for the settled receipt. SQLite SIGKILL on either side of COMMIT
keeps integrity. Native tool rounds keep their generation, so the postTools run
keeps its generation rather than linking a handover generation. Busy product
admission stays refused; queue modes stay private.

**Open after DE19b review (2026-12-01).** All three are reachable only through the
private inbox: queue modes are fixed when the scheduler first starts; a write
with an assistant tool call that the private DE19a path placed while idle can
still reach the provider; and a run that ends by reset without a successor is
shown as success by the CLI. DE19d takes over the last one.

### DE19c — preserve run ownership across generations and retries (implemented)

After DE18b, extend its persisted generation-to-run links across operator retry. Store each
retry generation's original run ID in the same commit as its audit. Validate the source,
conversation, run and unique successor before accepting a replay. Pi's live task pointer
changes at handOver. Retain historical links for S6 after live state clears. Provider
attempts within a generation retain its link. A retry of a settled submission preserves the
original receipt. Record attempt outcomes separately. Prepare provider context at the
selected run's committed placement boundary so an interleaved input cannot enter the wrong
request.

Files: `generation.py`, `resolution.py`, `product_binding.py`, `completed_projection.py`,
`event_projection.py`, `tests/durable/test_event_projection_crash.py`. Pi:
`generation.ts#startRun/handOver`, `harness-inbox.test.ts` (continuing handoff),
`harness-generation-recovery.test.ts`. DE11 operator authorization is native. Compare its
resulting membership and successor chain with the Pi run invariant. The operator edge can
ship after DE18b. End-to-end two-input replay needs DE19b, and host-death charging/backoff
needs DE17. Admit A, fail it, admit B, authorize A's retry, crash before and after the
successor/edge commit on each store. Repeat the nonce. Assert one successor, B absent from
A's retry request, and the retry answer, usage and events attributed only to A. B retains
its own run and result. Legacy single-root stores use only validated header/audit edges.
Missing or conflicting evidence keeps S6's refusal.

**DE19c delivery.** The audit commit stores the private run link
`pipy.run.retry` (run ID, source, the run's committed placement boundary,
retry chain); an active run is handed to the retry as Pi's `handOver` does.
DE20 derives a linked retry's request through a run cut (`context.run_range`):
entries up to the boundary plus the chain's own entries. A settled run keeps
its receipts and records `attempts`. `authorize_retry` runs after later runs;
the DE18b gate on sessions with tools is lifted. `retry_edges` validates every
link against the run seed, source, chain and recomputed boundary; stores with
older retries are linked to the initial run on open. `CompletedSnapshot.runs`
lets the event projection attribute a retry to its run.
`test_run_ownership.py` admits A, fails it, admits and answers B and retries
A (tool-free and with a tool round): B is absent from every retry request, A's
receipt stays, the retry's answer, usage and events belong to A, B keeps its
run. A failed retry and a retry of it form one chain. Memory and SQLite cut
either side of the retry commit and reopen twice, SQLite SIGKILL on either
side of COMMIT keeps integrity, and the repeated nonce finds one successor. A
moved, removed or unaudited link refuses. A run records its boundary
(`end`) when it ends, so a postTools write before a fault stays in its
retry's context. Open: the event projection still refuses multi-input runs
(boundary-placed entries, several inputs in one run). Opening still ends a
stranded latest run beside a linked retry of an earlier run (tested with a
directly stranded generation).

**DE19c on DE18d and DE26 (carried 2026-12-02).** The lifted gate applies to
DE18d's shared admission: a session with tools admits its next input after an
answer or a failure, in the caller's commit too, and also behind kept items
(DE19d's queued path no longer refuses tools). The run cut lives in DE20's
context derivation, which still returns an empty history for an empty
conversation so `nothing_to_answer` can end it; DE26's deferred partials are
unchanged, a retry streams them like any generation. `retry_edges` no longer
returns early before the first input: it scans every edge and refuses an
unlinked one there. `test_run_ownership.py` adds B admitted in the caller's
commit of a tool session and an idle continue after it, both absent from A's
retry. Open: a retry of a run a continue leads stays refused (it has no
input entry to seed from).

### DE18d — admit in the caller's commit and continue (implemented)

Share admission between both entry points. Require the caller's own Session transaction
before its first table write, including for no-key submissions. Extend record validation to
continue (placed without entry, done with answer or unanswered). Continue is idle-only,
places kept items first and joins the run without adding a user entry. Prepare the
transaction guard after DE18b.

Files: `submissions.py`, `records.py`, `session_core.py`, `tx.py`, `inbox.py` and
`tests/durable/test_submission_in_commit.py`. Pi: `harness-submit-in-commit.test.ts`,
`harness-continue.test.ts` (U38–40). A throwing outer callback leaves no entry, run or
binding. Reject foreign Tx, after-table-write admission, busy continue and idle input with
whenIdle=reject before any write. In an empty context a continue ends nothing_to_answer
with zero provider calls. On both stores cut before/after the outer commit, reopen and
repeat the key. Verify one run and no extra entry.

**DE18d delivery.** `test_submission_in_commit.py` admits inside the caller's
`acommit()` with a host document write before and a host entry after it, in
one commit. A raising callback leaves no entry, run, submission or header
change. A foreign, wrapped or synchronous transaction, an admission after a
table write (also a second one, also a continue) and idle input with
`when_idle="reject"` are refused before any write; a busy continue is refused
in the commit and through the product, after request-ID deduplication. A
continue in an empty conversation and after an answer ends
`nothing_to_answer` with zero provider calls and records `runFailure`. A
continue after kept items places the first follow-up, joins its run and both
settle with one answer. Memory and SQLite cut the outer commit for an input
and a continue on either side of storage, reopen twice and repeat the key:
one run, the host entry only after a stored commit, no extra entry. Review
follow-ups pin two concurrent admissions on one transaction, an admission
failing or cancelled after its first write (the commit is refused), a kept
input leading a continue's run before any input, a steer placed after a
continue, a tool session's first input after a continue, an unkeyed legacy
store and the same-key race keeping the first caller's payload. SQLite
SIGKILL on either side of COMMIT keeps integrity and replays to one run. At
the pin, the 36 upstream cases of `harness-submit-in-commit.test.ts` and
`harness-continue.test.ts` pass (snapshot of `f9a26365`, Node 26.14.0).
Native differences: admission writes only and the run waits for an explicit
`resume()`; busy input stays refused rather than steering; the in-commit form
is internal until DE31/DE43; no telemetry spans. Continue of an aborted tool
round and of a cut-off answer with tool calls are not pinned yet.

**DE18d on DE19d and DE20 (carried 2026-12-01).** `nothing_to_answer` ends
the run through DE19d's failed-run path in the commit that ends the
generation, so `afterFailedRun` keeps, withdraws (`run_failed`) or continues
(final boundary, successor keeps the failure) the queued items. An input
admitted behind kept items takes DE19d's queued path inside the shared
admission, also in the caller's commit. A continue after a model error
follows the policy: kept items are placed ahead of it under `keep`, only the
failed input is owed under `withdraw`, and under `continue` the successor ran
already. The continue's run opens at the failure's first entry only when
`runFailure` names the latest run. DE20's derived context returns an empty
history for a conversation without entries, which the answerability check
ends `nothing_to_answer`. `test_continue_failed_run.py` pins all three
policies for both endings on Memory and SQLite, an in-commit input behind
kept items, and a cut on either side of the `nothing_to_answer` commit under
`continue` with two reopens and a replay that requests only the follow-up.
Review follow-ups on the new base: a callback returning while its admission
runs refuses the commit; an in-commit admission is busy while a `resume()`
is active after its run settled; an input queues behind items a continue
kept before any input (product and in-commit), also in a tool session
since DE19c (before, it refused with `already_admitted`); a keyed
`submit()` takes the product control before a `resume()` called after it.

Coordinator decisions (2026-12-01): the public host-commit API (like Pi
`harness.commit`) comes with DE31/DE43, not DE18d. A different request ID
next to a running admission stays `busy`, as the DE18a test pins, for now.

### DE19d — failed-run policy and conversation abort (implemented)

After DE19b, record the ending task ID, settled input IDs, reason and optional detail/first
entry in runFailure for the remaining failure paths. Apply afterFailedRun keep, continue or
withdraw in the failure commit. Keep leaves the inbox for later admission, continue applies
final, withdraw settles queued inputs run_failed and retains writes. A conversation abort
withdraws queued inputs and retains writes. A task abort withdraws queued inputs
in the owned foreground conversations it drains and keeps the queue of the
conversation that contains the aborted task (Pi `harness-ownership`; native
pin `tests/durable/test_abort_queued_inbox.py`). Aborting a generation alone leaves the inbox
available. Connect public conversation abort only after DE16k–n supply its scope and joins.
Real interrupted/abandoned failure reasons also need DE17/DE16. Ordinary model-failure
policy can precede them. Explicit continue after a failure came with DE18d.

Files: `submissions.py`, `inbox.py`, `generation.py`, `session_core.py`,
`tests/durable/test_submission_settlement.py`, then the opt-in adapter in
`native/coding/session_controller.py`. Route each durable admission directly to its Session
line. The controller must never enqueue the same input in RAM. Pi:
`harness-submissions.test.ts`, `harness-failed-run-inbox.test.ts`,
`harness-run-failure.test.ts`, `harness-continue.test.ts` (U33/41). Cut both sides of
failure and abort commits on both backends. Assert exactly one done/unanswered per placed
input, no orphaned queue items, stable answers/reasons after reopen, kept writes, and
progress on new input after failure. Exercise both orders of withdraw vs placement. Parent
P11–P13 remain open through these gates.

**DE19d delivery.** `test_submission_settlement.py` ends a product run
`model_error` (with the response's error text), `interrupted`,
`restart_limit`, `aborted` (generation abort handler) and `faulted` in the
commit that ends the generation, and compares the settlements and
`runFailure` with Pi's. It covers all three `afterFailedRun` policies with a
queued follow-up and write, the next input queued behind kept items, Memory
and SQLite cuts on either side of the failure commit with two reopens and a
replay without a second provider request, and SQLite SIGKILL on either side of
COMMIT. `test_abort_queued_inbox.py` now asserts Pi's withdrawal: a
conversation abort settles the queued inputs in scope `unanswered`/`aborted`
in its mark's commit, a task abort those below the cancelled owner, and both
keep writes and the owner's own queue. The CLI exit code reports a run that a
queued reset ended without a successor as failed. Open: Pi's `orphaned` ending and the run end of a generation abort
handler cut off at the limit (both written by sync scheduler code), the
`no_model` and `turn_limit` endings (no native path), and
a public conversation abort of a bare generation root, which DE16l still
refuses. DE18d added `nothing_to_answer` and explicit continue after a
failure on this path.

## Weg zur opt-in-TUI

| Package | Preparation possible before product integration | Integration acceptance |
| --- | --- | --- |
| DE22 | Feed committed results through S5 transformation fixtures. Pin first-writer memo and afterRun replay cuts. | A transformed result is used once per committed outcome. A run remains busy through afterRun tasks before final inbox placement. |
| DE25 | Compare S5 budget admission in call order, including unoffered tools, parallel completions, terminate and handoff. | Admitted calls alone consume budget. The surviving generation and postTools boundary keep their run. Preserve the existing output-window decision. |
| DE26 | Define partial/terminal fixtures keyed by run, generation and attempt, including deferred-window loss and flush. | A reconnect replaces stale partials and reports one settled result and its usage. Test slow observers. |
| DE41 | Prepare legacy JSONL trees with branches, images and compaction and rehearse staging/rollback. | Kill on either side of activation. Reopen selects one writable authority. Import preserves history without fabricating past runs. |
| DE42 | Feed durable events into the existing reducer and rehearse isolated PTY kill/reopen tests. | After DE26 and DE41, an **opt-in** TUI killed in a tool call shows one result on the correct run and accepts the next prompt. DE43 adapters and DE44 defaults remain separate deliveries. |
