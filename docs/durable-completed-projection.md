# Committed completed projection (DE09)

## Authority and lifetime contract

DE09 builds on delivered DE08 `8571f88b`. The private Python observer reads the
existing Session authority. It neither activates the product factory/CLI nor
executes, prepares, resolves, reprices or accumulates anything while observing.

Acquisition captures one committed conversation baseline and registers later
notifications on the same Session line. The entire synchronous `read_on_line`
call runs off-host through `owned_call`; its actual worker owns the line ticket
until its read/registration body exits. Guarded reads and SQLite's existing
mutex retain backend/path ownership through cancellation and close.
The calling loop first applies Session's existing reentry guard, before any
await or drain-lock acquisition. Moving the read to a worker must not hide an
async caller that already holds that same Session line.
Acquisition has one strongly retained, loop-owned shielded `owned_call` task.
Canceling its API waiter latches abandonment immediately; subscriptions are
detached outside guards and a late worker offer unregisters itself. Cancellation
or teardown may finish every asyncio wrapper while the synchronous worker still
holds its real line ticket. Session close and SQLite path release wait for that
ticket, including when no backend call is currently underway.

Completed snapshots preserve canonical message/outcome values, real entry commit
sequences and store-scoped entity IDs. Open tool rounds expose only their actual
completed slot prefix; closed rounds use committed `pi.tool.round-order`, never
physical result-entry order. Whole native terminal outcomes and logical closed
rounds are distinct. Waiting/pending terminate holds are not terminal success.

Each attachment has one capture, one in-flight consumer and one coalesced pending
replacement. Synchronous notifications only filter owned changes and signal the
consumer loop. No callback, I/O, loop wake, Future completion or foreign-reference
disposal occurs under the lifecycle condition or the observer's signal lock.
Publisher threads never inspect foreign asyncio Tasks/Futures.

The caller initializes from `snapshot`, then starts one asynchronous listener.
Drain queues a real capture barrier and waits for successful delivery of that
revision or a newer replacement. It is not runtime idle or a durable consumer
acknowledgement. Stop prevents later callback admission and drops pending work;
an already admitted consumer callback remains caller-owned and is not joined.
Session close still retains actual accepted reads and runtime finalizers.

Reconnect acquires a fresh snapshot. Facts may be seen again; stable entry/task/
assistant IDs permit dedupe within the same store. There is no persistent watch
cursor or exactly-once callback promise. Listener failure affects only that
attachment. Internal Session failure preserves its current raw-publication
listener semantics; reopening recovers committed facts, not queued callbacks.

All original DE09 acceptance remains: independent commit-before-callback reads,
real process death after COMMIT/before delivery, ambiguous callback acknowledgement,
counted effects, listener isolation, coalescing and truthful drain/stop lifetime.
All 43 whole P rows remain OPEN. Full watch/stream/context/graph behavior retains
DE20/26/27/28; unsafe continuation DE13; the opt-in [Python factory](durable-product-session.md) in DE11 and CLI in DE12. The native
same-parent/Pi successor-task distinction remains DE15/28, and quadratic saved
request-history retention remains DE27/28 debt.

## Private API

Each `CompletedMessage` covers one entry with exactly one model message. Since
DE19b, placed application entries (a kind outside `pi.`) appear too, with
`application=True`; an application entry without model messages projects
nothing. The snapshot is the whole transcript, including entries before a
reset's head, not the active model context.

`await observe_completed(session, conversation_id)` returns a `CompletedWatch`.
The calling loop owns its `snapshot`, `start(listener)`, `drain()` and
`wait_closed()` operations. `stop()` can seal admission from another thread.
The API is a private native foundation; DE11/12 own product factory and CLI/TUI
activation. Existing state-first coding-session and AgentLoop paths are not
wrapped or replaced here.

Read `snapshot` immediately after attachment to initialize a consumer, then
call `start` once with an asynchronous listener. Start does not invoke that
listener inline or replay the acquisition value. Later dirty captures replace
one pending value. `snapshot` exposes the latest captured immutable value;
successful `drain()` returns the value actually acknowledged by that listener.
Drain queues its own capture barrier even when nothing changed. An older read
already in flight cannot acknowledge a newer drain. Canceling a drain waiter
detaches that waiter while capture/delivery continues. Calling drain directly
from its own callback, or either API from the same Session's held async line,
refuses promptly.

Callers must stop an acquired watch before destroying its loop; DE11/12
activation must own that cleanup. If a caller abandons it instead, the next
publication checks the loop's public closed flag before relevance filtering and
detaches even for another conversation. This uses no foreign Task/Future access
and does not advance the chosen conversation's sequence. A completely idle
Session can retain the abandoned subscription until its next publication or
Session close; this is a lazy fallback, not an idle-loop termination guarantee.
DE28f kept this fallback (see Publication cost debt below). No timer, GC hook
or second lifecycle owner is introduced.

Each message carries its actual entry ID and persisted `EntryLookup.commit_seq`.
`publication_seq` is the most recent relevant public commit notification covered
by the held-line capture; the acquisition baseline has no invented global
watermark. `revision` is local to this attachment and is neither a public commit
sequence nor a durable replay cursor. Reconnect starts a new local revision
sequence from a new snapshot. Consumers can use conversation plus entry/task or
assistant IDs to deduplicate within the same store; IDs do not identify entities
across unrelated stores.

Snapshots contain immutable canonical completed messages, retained provider
outcome payloads, native tool outputs including completion time/duration, logical
closed rounds, actual terminal task outcomes and the committed usage document.
Assistant messages retained from an interrupted or retried attempt carry
`intermediate=True` in the snapshot and `"intermediate": true` in CLI JSON.
They contribute to the transcript and usage while the turn stays open for its
next attempt or terminal outcome. There is no second usage accumulator. Calling `CompletedMessage.decode()` or
thawing an owned payload yields fresh descendants, retaining raw argument text,
correlation/signatures/images, absent versus null structured output, numeric
type/signed zero and optional usage presence. Outward completion DTOs exclude
saved requests, provider settings and private material pointers. Observation
neither reconstructs credentials nor requires current tool registrations.

Task receipt documents retire at terminal settlement. The projection reads
retained assistant/result entries and terminal records instead. An actual
terminal outcome can be failed, aborted, orphaned or faulted; terminal does not
mean completed success. A `ClosedRound` exists only when committed
`pi.tool.round-order` says so. The same native generation parent can close a
round and prepare a fresh request while remaining nonterminal. Since DE25b1 a
terminate result holds nothing: the round closes in call order, and a round
whose every result terminates ends the run with a terminal parent. Only a
blocked generation that a pipy before DE25b stored is still held. A handoff's
`pi.reset` entry (DE25b2) projects as its user message; it heads itself, so
the provider context restarts there.
Terminate controls execution eligibility, not visibility of already committed
facts: a following unavailable-call error remains visible until an actual
unfinished earlier slot ends the completed prefix.

The first observed end reason stays fixed. A healthy Session close begins with
`ended`. A Session failure observed on close or during a guarded read gives
`failed`, including a failure while capturing the baseline. Cancelling an
acquisition ends its watch with `aborted` and propagates `CancelledError` to
the caller. Explicit `stop()` gives `stopped`; a failing consumer gives
`listener_error`.

Two reasons are native to this projection. `capture_error` covers an
unreadable projection on a healthy Session, including unknown completion
formats, newer document versions, unsupported parent/fork/head/edit context,
foreign links and malformed correlations. It also ends an acquisition that
another unexpected error interrupts, such as an interrupt or a default executor
that has already shut down. `loop_closed` covers loss of the consumer loop or
its task handoff. All end tags are payload-free. DE28 owns
the full P28 watch-end/event-stream API.

## Publication cost debt (DE27/28/41)

The pending count is bounded; snapshot bytes are not constant. Until DE28f
each active watch thawed complete immutable table writes to inspect their
identity, including task checkpoints on other conversations: O(W×H) copying
for W watches and H publication payload bytes on the post-adoption
mutation-line publication path.

Since DE28f the filter reads each write's `StorageWrite.head` (table, record
ID, conversation, terminal task state), which the write derives once when it
is made, and thaws nothing. A watch adds a constant to a publication: the
counted budgets in `tests/durable/test_publication_budgets.py` (thawed tokens
on the publishing thread, W = 1 and 16, H = 6,146 tokens per value, Memory,
SQLite and a reopened file) allow each watch at most 64 tokens of a
publication on another conversation, where one watch used to add about
20,000. A relevant publication still makes each live watch capture its
snapshot (O(conversation) per watch, coalesced while one runs): on a worker
thread, so the publisher does not wait for it, but as a read on the Session
line, so the next commit does. The watch a run executes under is not live
(`observe_completed(..., live=False)`): it reads when it attaches and for the
run's result, and `ProductWake` wakes the run on every commit; a tool's
progress therefore costs one read per shown view, none for the run. See [watch
evidence and budgets](durable-watches.md#evidence-and-publication-budgets-de28f).
The supported load (16 watchers, 16 MiB of history per conversation, no
silent history loss) and its measured values are DE45g's: see [supported
load](durable-watches.md#supported-load-de45g). DE27/28 keep the request-history format, migration and
storage-byte obligations.

DE28f also checked the end reasons against a DE28 conversation watch side by
side: the five shared reasons arise from the same causes; ends stay
payload-free and the abandoned-loop fallback (next publication or close)
stays, because a DE28 watch has no consumer loop to lose.

## Acceptance and reference boundary

Focused Memory and real SQLite tests exercise automatic commit-to-callback
delivery before explicit drain, actual two-tool rounds and the following answer,
independent entry/task readback, saved slot prefix ordering, rich fidelity and
consumer isolation. They include actual process death after COMMIT/before the
callback and after a consumer's keyed write/before callback acknowledgement.
Fresh reopen plus two drains preserve independently counted provider/tool
attempts and applications. The consumer ledger demonstrates caller-owned
deduplication; it is not projection state or a universal exactly-once guarantee.
Before-commit, lost-ack and adoption faults expose no unacknowledged round and
reuse old receipts; an explicitly resumed following provider turn is a new
legitimate continuation.

Actual held reads, cancellation after registration and complete consumer-loop
teardown prove independent-process SQLite open refusal until real ticket exit.
Stopped or failed watches drop pending deliveries and do not join an admitted
arbitrary consumer callback. Callback lifetime is distinct from Session-owned
read, provider, tool and finalizer lifetime.

The source-closed `completed-projection-v1.manifest.json` is parented by the
existing tool phase. `scripts/durable_completed_comparison.py` executes pinned
Pi `Harness` and `Conversation.watch` with only a fixed provider stream and
synthetic tool boundary. Release 1.5 removed `watchEvents()`, so automatic
delivery and reconnect are observed through the conversation watch alone. The common projection compares
logical completed roles/results, actual usage/ledger totals, automatic delivery,
independent commit readback, listener isolation, same-store reconnect identity,
stop observation and unchanged effect counts. Pi's raw views/task graph
and exact native canonical facts remain separately retained. It does not claim
full structural view ordering, Pi's 100-frame buffer, event-stream/partial parity
or provider/finalizer lifetime parity. Pi successor-generation tasks versus the
native same-parent fresh request remain DE15/28 obligations.

Every semantic mutant executes the real comparison CLI with positive exit0 and
negative exit1; malformed bodies separately require exit2. Raw schema-valid
faulted tasks and doubled committed aggregate usage without changing settlement
keys must fail the actual completed/usage predicates. Postexecution attestation
runs in a separate fresh Python process and binds source, modules, artifacts,
inputs, actual process receipts and both raw/common numeric profiles. The
recorded native modules must hold every module the attesting process loaded
and may add the run's lazy imports, each inside the closure with its current
bytes (DE45h4, the shared check of the checkpoint, generation and tool
phases). Final
independent review, full/platform/docs checks and two fresh cumulative18-phase
chains still gate delivery. Full Durable feature completion is later work.

## Operator outcome privacy (DE10)

[Operator retry](durable-inspection.md) preserves old uncertainty only in a
private conversation audit. CompletedSnapshot continues projecting actual
terminal outcomes: the old tool outcome is exactly
`{"status":"aborted","reason":"operator_retry"}`, with no result, replacement
linkage, checkpoint, intent, prepared arguments or material authority. Numeric
replacement linkage belongs only to the explicit operation response/private
winner. Real saved-frame/material negatives test actual DTO values, not repr.
Pure operator metadata uses a separate allowlist and never attaches a watch.


The opt-in [DE11 async product session](durable-product-session.md) now composes
this existing native authority. It admits one input atomically, executes only
on explicit resume, and closes through actual Session ownership. Python
activation does not activate the CLI or change legacy defaults. Full private
target binding still occurs at first prepare; CLI/live and pre-prepare P16
acceptance remain DE12. Broader parity obligations remain OPEN.

## Diagnostic and failed tool facts

DE13b permits the strictly validated ordinary `tool_error` failed child as a
result-bearing slot. Every pure reader uses the shared ownership/cause/arena
predicate. Its internal entry carries the actual saved receipt2; completed
messages expose only the nested full fact and deterministic model projection,
never private receipt intent or prepared/workspace/key fields. Existing normal
fact1 entries keep their historical format and do not acquire a receipt-carrier
requirement. C1 additionally permits the exact `interrupted` fact2/cause with
all three required recovery keys and the matching raw FAILED error. The public
message exposes retained output/details/diagnostics and the fixed uncertainty
notice; its private receipt intent/key/workspace remain excluded. Generic failed,
foreign or malformed children do not become continuable. Missing counter keys,
wrong controls and wrong terminal causes refuse through the same shared reader.
See the [C1 tool contract](durable-tools.md#interrupted-recovered-execute-continuation-de13c1).


## Explicit historical decision acknowledgements

An adjudication acknowledgement is not a CompletedMessage or a tool result. The
separate private audit never enters projection. Normal settlement keeps the
existing fact1 projection or single actual receipt2 carrier; post-decision
fault/abort replay acknowledges only the decision, without inventing an entry.
See [historical adjudication](durable-adjudication.md).

## Committed event projection (S6 skeleton)

`CommittedEventProjection` (`native/durable/event_projection.py`) turns these
snapshots into the agent loop's own `AgentEvent` vocabulary for an
`AgentEventSink`. This is the mapping of the
[loop integration design](durable-loop-integration-design.md), section 4.3,
before DE26:

| Committed fact (key) | Events |
| --- | --- |
| input entry (`entry:<id>`) | `AgentRunStarted`, `TurnStarted(0)`, `MessageStarted`/`MessageCompleted` of the input |
| assistant entry (`entry:<id>`) | `TurnStarted(n)` after a closed round, `MessageStarted(n)` with the loop's empty assistant, `MessageCompleted(n)`; without calls also `TurnCompleted(n)`, failed for Pi's error stop; a provider-cancelled (aborted) assistant emits `RunCancelled` with the adapter's reason before its message and a cancelled turn, and the run ends cancelled |
| tool result entry (`entry:<id>`) | `ToolCallStarted(n, call)`, `ToolCallCompleted(n, result)` with the committed execution time |
| closed round (`round:<assistant id>`) | `TurnCompleted(n, succeeded, assistant, results)` |
| generation terminal outcome (`outcome:<task id>`) | `AgentRunCompleted` and `AgentRunSettled`; an aborted run first emits `RunCancelled`, a failed one carries the durable cause as its failure (`durable_<status>`) |

A fact's events are emitted together and once: the projection skips keys it
has delivered, so a redelivered snapshot or a reconnect with the delivered
keys emits nothing. The keys are the caller's cursor (`delivered`,
`on_delivered`); like DE09's consumer ledger, a crash inside one fact's
delivery delivers that fact again. Facts follow the snapshot's committed
order, which is commit order except that a tool round follows its committed
round order. Each `ProjectedEvent` carries its fact's key and commit sequence:
the entry's own, a closed round's last committed result, and for a run outcome,
which has no entry, the publication that made it visible (so only a lower
bound, tied to the snapshot that showed it). The sequence is not an ordering
key, because a round's results follow the round order. A generation that ended
before committing an assistant (for example at the restart limit in its
prepare phase) belongs to the last input before it (entries and tasks share
one global id sequence, and a generation is created after its input) and
ends that run, after the loop's failed `TurnCompleted(0)` for a preparation
failure. Without run attribution for every generation (a snapshot without
DE19c run links, see below): when an earlier run has a failed, faulted or
aborted generation, any
later run's generation, with or without an assistant, may instead be an
operator retry of it (a retry is allowed after a later input, and the
snapshot does not record what it retries), so it is refused instead of being
projected into a run it may not belong to; so is an assistant of a generation
created before its run's input. A refusal raises before anything is emitted
and blocks the whole conversation's projection, earlier completed runs
included; even a cancelled run 1 followed by a second message triggers it.
DE19b inbox boundaries can place several inputs: the projection also refuses
a snapshot with an application message (`CompletedMessage.application`), a
user message a generation placed (a steer or boundary input, `by_task_id`
set), two adjacent user messages (one run holding several inputs), and a
generation that completed with a tool-calling assistant (a run a queued reset
ended unanswered). DE19c's run records must replace these refusals before
multi-input product wiring (DE42/DE43). Since DE19c the snapshot carries
`runs`, every product generation's `RunLink(task_id, run_id,
input_entry_id)`. When every generation in it has a link, a failed earlier
generation no longer refuses later runs, an input that opens its own run may
directly follow an earlier run's input (that run ended without an
assistant), and an operator retry projects as an
attempt of its run: `attempt:<task id>` emits `AgentRunStarted` and
`TurnStarted(0)` before the retry's first assistant (the retried input is not
emitted again), the retry's messages, tool results and usage form that run's
result, and `outcome:<task id>` ends it. A retry that ended without an
assistant projects its failed attempt before the next input. The multi-input
refusals above remain. The run's usage is the loop's: the raw provider samples of the
committed provider outcomes, and the cost each assistant was priced at.
Without run links, an operator retry's new generation in a run whose
generation ended, with or without an assistant and whichever of the two
committed one, is refused with an error, not projected; so is a generation
older than every input.

Its one product consumer is the opt-in `pipy durable tui` (DE42), through
`native/ui/durable_transcript.py`; `DurableProductSession`, the headless CLI
and the ordinary TUI do not use it, and a refused shape stops that view's
drawing and input. Retry attempts project from the DE19c run links;
queued-input and provider-failure events still wait for DE18/DE19 run
membership, a terminate hold or blocked generation emits no
run end yet (DE25), and partials and tool progress are DE26.
`tests/durable/test_event_projection_crash.py` kills a real SQLite run after
the generation's settle commit, after the first tool result's commit, and
after the run settled; the reopened process emits each remaining event once
and the two processes together emit the loop's events for the run in order.
