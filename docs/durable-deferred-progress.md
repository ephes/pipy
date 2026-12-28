# Deferred progress commits (DE26)

Pi durable 1.5 shows streamed progress before Storage stores it. A Session
commit can ask to be deferred; the Session then adopts it in memory and stores
it later (bridge U20). The private native Session in
`native/durable/session_core.py` implements this for progress-only commits.
It does not make durable execution the product default, and the normal TUI is
unchanged. [Release 1.5 bridge](specs/2026-11-03-durable-release-1.5-bridge.md) ·
[Execution plan, DE26](specs/2026-10-19-durable-execution-plan.md)

## What a deferred commit holds

`Session.commit()` and `acommit()` accept
`persistence=DeferredPersistence(within_ms=None)` (or the shared `DEFERRED`).
The default and `IMMEDIATE` store before the call returns. A deferred commit
is held only when it writes exactly one document, and that write changes an
existing document incarnation of one of these kinds:

- a conversation document with `history="latest"` and `fork="initial"`, as in
  Pi;
- a task document whose definition sets `deferrable=True`. This is a native
  layout choice: native keeps generation partials in a task document, which
  retires with its task. Pi keeps them in the conversation's `pi.live`.

Anything else stores at once: a table write, a document creation or
retirement, another document kind, or a mix. A deferred commit that reads a
held document it does not write also stores at once, with that document's
held changes first, so Storage never keeps a value derived from changes it
lost.

A deferred commit that writes more than one document stores at once, with
the held changes of every document it reads or writes. No hold is kept per
document across documents, so no held change depends on another hold, and a
later commit that stores one document can never leave a value derived from
one a crash then loses. This is a native rule (coordinator decision,
2026-12-01); Pi 1.5 queues each document of such a commit separately.
Generation partials write one document and stay deferred.

`within_ms` must be a number of milliseconds, 0 or more, or `math.inf`;
anything else raises `TypeError` before the commit runs.

A held commit is adopted at once. `snapshot()` and later transactions see its
value. Its operations queue per incarnation, and the cached revision stays
pinned until it is stored. A token of another version refuses as before and
keeps the held revision. The commit gets no Storage call and no seq. Host
commit observers (`observe_commits`) see nothing yet. Internal followers are not
called. Document observers (`observe_doc`, DE28a) see it at once, as in Pi,
and nothing more at its store ([watches](durable-watches.md#document-observers-de28a)),
and so do document watches (`watch_doc`, DE28b) and conversation views
(`observe_conversation`, DE28c) of a conversation document they mount. The
conversation watch and the task graph follow in DE28d–e.

## What stores it

Held changes are stored in four ways:

1. **The next writing commit that reads or writes the incarnation.** This
   includes a commit that only acquires the document and writes something
   else. Its held operations precede the commit's own operations in one
   `document.change`. A retiring commit stores them before the retirement.
   A commit with no writes stores nothing. An unrelated commit also stores
   nothing.
2. **The deadline.** Each hold keeps the earliest deadline of its commits. The
   Session arms one timer for the earliest deadline of all holds. When it
   fires, every held document is stored in one Storage commit. The default
   window is `Session(persist_within_ms=...)`, or 1,000 ms
   (Pi `settings.progress.persistWithinMs`). `math.inf` arms no timer.
3. **`unload_documents()`.** Held changes are stored before the cache is
   dropped.
4. **Close.** Held changes are stored after the commits admitted before close.
   A failure there fails the Session; the end reports it.

When Storage refuses a commit's batch before the backend, every held
operation stays held. A failed Session stores nothing more.

The store writes a delta of the held operations, appended in commit order.
Pi's Chord merges adjacent appends; native concatenates them. It writes a base
instead when a held commit selected one through its checkpoint policy, or when
more than 10,000 operations are held (Chord's `MAX_PENDING_OPS`). After an
overflow, durable observers get one root replacement. Each store counts as one
delta for the checkpoint count.

Host commit observers get what each Storage commit stored, so a replica of
live document state built from their publications equals Storage. One
exception, as in Pi: when a commit retires a held document, Storage gets the
held change and the retirement, and observers get only the retirement. Internal followers see only a
commit's own changes, since memory already had the held ones. The line stays
held through storage (deviation D1), so every hold and store is a line job.
A timer fire on an event-loop thread, or delivered inline by the host while
the line is held, runs the store on a short-lived thread once the line is
free. A delivery of a superseded timer stores nothing. When Storage refuses a
deadline batch before the backend, the Session fails, since nothing else
would store it on time. `aunload_documents()` makes the held batch's Storage
call off the event loop and keeps the line through storage and settlement,
even when its caller is cancelled; publication runs on the loop. When the
close drain finds held changes on an event-loop thread, it runs with the
backend close on a scheduler's close runner, as that close already does;
without a scheduler it runs on an own non-daemon thread, independent of the
loop and its executor.

A deferred commit reads the clock for its deadline before adoption: if that
raises, or the Session failed meanwhile, the commit fails and nothing is held. When the commit then arms or
replaces a finite timer, it reads the clock again, so an overdue hold is due
at once. If it raises an
`Exception`, the error is reported and the timer is armed at once. Any other
exception arms the timer, fails the Session (which then stores nothing) and
propagates. A host disarm interrupted while the timer moves on still leaves
the replacement timer armed before the interrupt propagates. A host
`set_timer` that raises an `Exception` is reported, and the Session arms its
own timer thread instead. If the host arm, or the report of its error, is
interrupted (for example by `CancelledError`), the Session also arms its own
timer thread and re-raises afterwards, so a held change always has a timer. The Session's
own timer thread waits at most `threading.TIMEOUT_MAX`; a longer window
stores early instead of losing its timer.

## Generation partials

Native generation streams its partial into the task document
`pi.generation.partial`, which opts in with `deferrable=True`. The provider
thread only records what text and thinking grew by; it never waits for a
commit. The phase loop commits those appends at most every
`partial_interval_ms` (default 100 ms, Pi `progress.partialIntervalMs`), with
one commit in flight, as deferred commits. When the provider returns, the
throttle stops and the dispatch awaits the commit in flight, so no stale
partial lands after the outcome. Appends not committed by then are dropped,
as in Pi; the answer, a failed attempt or the abort conversion replaces them.
`define_generation(..., partial_interval_ms=...)` sets the interval. A failed
progress commit stops the throttle and does not fail the attempt; Pi reports
it to the host, and native has no host report surface for it yet.

A commit appends to the last block only while that block holds fewer than
4,096 characters; otherwise its text starts a new block. One large delta can
therefore make a block longer than that. Appending re-reads only the last
block. Conversion and readers join adjacent blocks of one kind once per run
(`partial_blocks`), in linear time.

Service envelope (U58; DE45g-F4, an accepted limit since DE45g4): a
partial's stored bytes follow the new text, but its CPU has a part that
grows with the answer streamed so far. The Session's draft, the storage's
apply and its stored document, and the scheduler's publication each
materialize the whole partial document, which grows by one block per 4,096
characters: about 4 JSON container visits per block on top of about 308
fixed ones per partial, on Memory and SQLite alike (count profile, one
partial per 1 KiB chunk: 805 visits per partial averaged over a 1 MiB
answer, 1,302 over 2 MiB). On studio (macOS, M4 Max, 1-minute load 17
to 30, DE45g4), one partial per 1 KiB chunk costs 3.0 to 5.5 s of
producer CPU for a 1 MiB answer and 8.5 to 10.1 s for 2 MiB on Memory
(median ratio 2.82), 3.9 to 4.3 s and 10.2 to 10.4 s on SQLite (2.54),
that is 4.2 to 5.2 ms per partial averaged over a 2 MiB answer (later
partials cost more than earlier ones); the tool output path stays at
2.01. On a quiet atlas (M5 Max, 1-minute load about 1, DE45q) the same
workload costs 2.2 s for a 1 MiB answer and 6.1 s for 2 MiB on Memory
(ratio 2.74, about 3 ms per partial over 2 MiB) and 5.6 s and 11.3 s on
SQLite (2.02: its fixed per-commit cost dominates at these sizes); the
tool output path stays at 2.02. Partials commit at most every
`partial_interval_ms` (100 ms by default), so their number follows the
stream's duration, not its length: a 2 MiB answer streamed over one minute
makes at most 600 partials. A constant cost needs document values that
share unchanged structure across the Storage contract's materialized
document and the publication's value; both carry the whole value, so the
stored format and these contracts stay as they are.

Every commit that consumes or clears the partial reads it in a writing
commit, so it stores the held text with its own changes. This covers the
receipt, a retry charge, an abort conversion and the start of the next
attempt. Recovery after a crash converts only the stored partial into an
aborted assistant entry and charges its usage once. A stream that crashed
before its first store leaves no aborted entry and records no usage (U20).
A clean close stores everything held, so the reopened run converts all of it.
The partial changes no task record, so progress commits never reset the
restart count. A partial shown from memory accepts no input and settles no
tool; only the committed answer does.

## What a crash loses

A crash loses what is held: Storage keeps the last stored state, and reopen
holds nothing. The loss is at most the window plus the line and I/O delay, and
the held line of D1 can lengthen it. Only state whose loss is acceptable, such
as streamed progress, may be deferred, and nothing durable may depend on it
without reading it in a writing commit.

## Not covered here

- Tool output progress (`pi.tool.progress`) still commits immediately. Its
  writer acknowledges persistence, and recovery classifies with what it
  stored. Deferring it changes that contract, and the slot's deferred
  `running` status (U21) needs the DE25 tool slots.
- The attempt presentation and slot status in `pi.live` (U21) and run/retry
  links need DE18d/DE19b–d.
- Document observers, watches and conversation views see held commits
  (DE28a–c); the conversation watch and the task graph are DE28d–e. The opt-in TUI is DE42. The
  ordinary TUI is unchanged.
- Product settings do not expose `persistWithinMs` or `partialIntervalMs`
  yet; the product uses the defaults.
- Documented limit (coordinator decision, 2026-12-01): the close drain with
  a scheduler rides the scheduler's executor close runner, as the close-time
  task rewrite already does. If a host shuts that executor down with
  `cancel_futures=True` while the drain is queued, close does not finish and
  held changes stay unstored. Without a scheduler, a backend close claimed on
  the loop after an executor shutdown runs inline on the loop. A general
  "close never on the loop" change is a separate later slice.

## Evidence

`tests/durable/test_session_deferred_commits.py` ports Pi 1.5.0's
`session-deferred-commits.test.ts` to Memory and SQLite. It covers hold
eligibility (including the native one-document rule), folding into a writing
or reading commit, failures before Storage, the deadline and its timer,
close, unload, retirement, bases and overflow, observer replicas and a failed
Session. Three SQLite children send themselves
SIGKILL: while a commit is held, and before and after the deadline store's
`COMMIT`. Reopen shows the last stored text each time.

`tests/durable/test_deferred_progress.py` runs real generation over a
streaming provider fake on Memory and SQLite. It ports the generation part of
Pi 1.5.0's `harness-deferred-progress.test.ts`. Partials show at once and are
stored together at the deadline. A crash before the first store leaves
nothing, and one after it converts only the stored text, once. A clean close
stores everything, and a third-party reader stores the held partial. Deltas are
throttled into few commits. Two SQLite children send themselves SIGKILL while
the partial is held, and after it was stored with an unstored suffix.
`tests/durable/test_stream_projection_vectors.py` keeps the reducer and
projection vectors that need run links.

`tests/durable/test_deferred_progress_reopen.py` compares storage by a
reading commit, a deadline and a clean close, and the loss on a failed
Session, with a pinned Pi 1.12.0 capture on Memory and SQLite. The
two-document commit is the declared difference above.
[Pi comparison](specs/2026-10-19-durable-execution-evidence.md#deferred-progress-across-crash-and-close)
