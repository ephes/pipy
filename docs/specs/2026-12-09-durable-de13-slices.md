# DE13 — resolving historical blocked model-tool calls

**DE13 is accepted on branch evidence (2026-12-10).** DE13d–h are on main, every run's
acceptance below holds, and the parent is no longer parked. The acceptance
is formal with the coordinator's integrated gate (`just test-full` and the pinned reference chain on the integrated revision, run before the push)
([acceptance evidence](2026-10-19-durable-execution-evidence.md#de13-parent-acceptance-2026-12-10)).
Whole P21 stays OPEN for DE16, DE24 and DE31.

**Implement DE13d → e → f → g → h in order.** The parent can close when a
supported old call has one evidence-based way to continue and an unprovable call has a tested,
non-dispatching hold. Closing DE13 does not certify that every old effect can be
reconstructed. This is the contract for those five runs. The baseline is `aa4faec2`. [Plan and
P21](2026-10-19-durable-execution-plan.md) · [C1/C2 delivery
evidence](2026-10-19-durable-execution-evidence.md#de13c2-explicit-historical-adjudication) ·
[Delivery status](../durable-plan.md)

## Which records are at issue

Start from the persisted frontier. A failed write of a blocked checkpoint can leave a
**running execute** in storage. That uses C1. A saved settle uses ordinary settlement. A
validated earlier adjudication uses its own nonce recovery even if settlement has since
reblocked. The new operation targets only a still-undecided, pending, directly model-owned
`pi.tool` in a waiting tools round, with a supported v1 *checkpoint* of phase `blocked`.
Checkpoint version and task definition version are distinct. Generation, nested calls, abort,
orphan and restart-limit recovery keep their existing routes. [Tool
execution](../durable-tools.md) · [C2
contract](2026-10-27-de13c2-explicit-historical-adjudication-plan.md)

Two old writes produce the same `{phase: blocked, version: 1, reason: incompatible, intent:
null, call}`. The B call handler could reject a sequential registration before allocating its
call key. The B settle handler could fail to validate a receipt after an effect and clear the
checkpoint intent. Conversely, DE12 and B can retain the *same prepared intent* on either side
of an unsafe append. B's `invalid_result` can follow loss of reporting infrastructure after
the append. A progress count of one is compatible with zero applications. An observer's
knowledge of where a fixture was killed is a test oracle, never an input to automatic
migration. See [old producer joins](../../tests/durable/test_c2_historical_joins.py) and
[typed controls](../../tests/durable/test_tool_recovery_historical_holds.py).

Apply the following table **in order**, after verifying the graph. Read actual document
metadata, including family, address, task scope, incarnation and version, before interpreting
a value. Absent and a present, supported, exactly empty object are distinct observations.
Inspect and open remain passive. “Migrate” means an explicitly invoked, scriptable,
single-task operation requiring no external witness. Ordinary resume does not perform it.

| Stored evidence | What it establishes | Disposition |
| --- | --- | --- |
| A decision already exists | Its validated audit and current receipt, entry or permitted terminal state identify the first decision. | Replay the winning operation. Never apply a fresh decision, even on a validation reblock. |
| A nonempty supported receipt with non-null prepared intent binds the call, key, saved declaration, workspace and result. Any frame intent agrees. | The actual outcome was committed. Its error or success has exactly the meaning in that receipt. | Migrate to ordinary settle on the same child, preserving the receipt byte-for-byte. Existing C2 `receipt` remains valid. Ignore synthesis-only progress and restart counts. |
| A supported receipt has null intent, the frame is intent-less, and its own call, result and key agree with the slot and the child's independent committed `pi.tool.call-key` memo. | A real pre-intent outcome can be durable, for example a rejected malformed call. No preparation reconstruction is needed. | Migrate the actual receipt unchanged. Enforce all current receipt/ending rules, including the limited null-intent restart-limit form. A null-intent receipt alongside a prepared frame, a missing independent key or a contradiction stays held. |
| Any other nonempty receipt, unknown document version (even with value `{}`), malformed address, duplicate or contradictory carrier | There may already be a first winner. The reader cannot certify it. | Preserve it. Return `receipt_held_needs_repair`. Neither an operator assertion nor an external effect record supersedes it. A future decoder for an identified producer can move it to a supported class only after lossless validation. |
| Absent or exact default-empty receipt, intact matching prepared intent | Preparation was committed. Whether execution started, partially acted or finished is unknown. | Keep the existing explicit C2 `adjudicate_interrupted` path. It can commit an uncertain interruption with matching retained output/details/diagnostics and nullable counters. Migration alone leaves it held. Invalid synthesis dependencies still refuse. |
| Absent or exact default-empty receipt, null frame intent, supported call identity | The round identifies a call. A memo or progress may identify an attempt, but cannot by itself establish an effect, final arguments or a result. | Require independent evidence for the verifier below. In its absence return `not_supported` and keep the original hold. A genuine pre-intent hold can be keyless. |
| Broken or ambiguous authority, including wrong owner, fork, call, offer, slot or progress binding | The candidate cannot be tied to one eligible call. | Refuse without writes. An external witness cannot cure a bad graph. Leave unrelated healthy work usable. |

For every fresh transition, apply the C2 header/root/selected conversation, parent/child,
assistant, provider correlation, saved request/offer, earlier result prefix, later-slot,
ownership, reservation and catalog checks on the Session line. Reject a result entry already
claiming the target slot. Check live descendants, owned conversations, flags and retained
controls before changing anything. Accept only the graph shapes the applicable existing
settlement supports. The verifier's new keyless settlement is restricted to a leaf with **no**
descendants. Preserve a legal first winner's controls exactly. The later round follows its
normal control semantics, including a legitimate termination under the saved catalog. A changed catalog permits only a
closed noninvoking recovery frontier. Any sibling requiring replay refuses. Keep the
saved-order intersection for the next request.

**Decision: one frontier predicate for admission and resume.** Under a changed catalog the
existing preflight inspects only task rows, while `generation.tools` starts an unstarted
sequential slot from the saved offer (`start_next`) before it applies the catalog
intersection. A same-named replacement tool could then run. So a changed-catalog frontier
counts every slot of the round, not only existing rows: any slot without a task or entry
refuses `incompatible` and the call stays held until the saved catalog is restored. That is
the simpler rule; it needs no new dispatch guard. Termination is refused, too: the run-end
path after a `terminate` selects its hooks from the registry when the phase starts, so no
admission check can bind it, and an `afterRun` hook can dispatch extension tasks. So under a
changed catalog the predicate refuses `incompatible` whenever any result of the round,
recorded or projected, carries a `terminate` flag, whether or not the round would actually end
(the rule of `terminate_index`, which the resume preflight already applies); the call stays
held before any write until the saved catalog is restored. Admission counts the
controls of recorded results, the target and every sibling's pending valid receipt; a C1
interruption carries none, so admission sees every possible termination. The existing `_recovery_preflight` refusal of a recorded termination stays. The
maintenance admission and the resume preflight call the same predicate. A catalog that
changes again after a committed decision can still make the next resume refuse; that is a
hold, not a loss, and restoring the saved catalog releases it. DE13e covers the admission
refusal of a receipt carrying `terminate` under a changed catalog with no write, also in a
two-call round whose other result does not terminate, and its acceptance
with the saved catalog; DE13g covers an unstarted later sequential slot on both stores. Read [adjudication
policy](../../src/pipy_harness/native/durable/adjudication_policy.py) and [recovery
admission](../../src/pipy_harness/native/durable/recovery_catalog.py).

## Decisions for implementation

1. **One targeted maintenance entry point.** Add `verify_blocked(task_id, *, nonce,
   witness=None)` to the product SDK and `pipy durable verify-blocked --task ID --nonce HEX
   [--witness FILE]` alongside the existing adjudication command. Both use the same operation.
   Omission selects evidence-only migration of a valid receipt. Supplying a witness selects
   verification of the intent-less absent/default-empty class. A syntactically valid but
   inapplicable proposal refuses. This supports scripted upgrades without making open or bulk
   scanning mutate a store. Use the existing 32-character lowercase hexadecimal nonce
   validation. Fresh admission takes a matching profile. A supplied wrong profile refuses even
   on replay. The maintenance operation never starts a scheduler, resolves a tool, runs
   prepare/execute/hooks, calls a provider, changes the offer or authorizes retry. Continued
   execution needs a separate normal resume and any existing retry-successor selection.

2. **Trust the operator for provenance and the verifier for binding.** The operator obtains a
   final, read-only record from the system that owned the original operation. Use a closed
   version-1 witness containing the source kind, immutable source record ID and digest,
   product binding (store/workspace and original submission/root), conversation, parent, task,
   assistant, call ID/name, historical key if present, and one of the following two facts.
   Check exact types, identity, correspondence to the selected store and the original source
   record. A source must have recorded the join at the time of the operation. For older stores
   without a submission request ID, match the bound root and its committed initial entry as
   well as the historical operation IDs. A copied store or fork with an ambiguous source join
   stays held. Matching a filename, current file contents, arguments or a reused provider ID
   is insufficient.

   - **`not_applied`** requires a final positive barrier. Accept an original admission journal
     recording that this exact call ended before dispatch, or the effect authority's
     irrevocably closed, never-applied record covering every possible effect of the exact
     operation. An outstanding writer that can still act defeats a negative witness. For a
     keyless pre-intent call the original admission journal must carry the full call/owner
     binding. Absence of a ledger row, a timed-out lookup and a still-running request cannot
     prove this fact.
   - **`applied`** requires an immutable committed effect record tied to that attempt. It
     proves at least the recorded effect. It supplies neither the tool's return value nor
     proof that every side effect finished. A different attempt, ambiguous mapping,
     contradictory progress or nonfinal source leaves the call held. For a keyed source, the
     key must match independently retained task authority. A keyless source must itself bind
     the full original call/owner tuple.

   The input is one local evidence export with the original record and its binding. Decode the
   record by source kind and derive the decision from its terminal state. Recompute the digest
   over the detached canonical record with the existing audit fingerprint. For example, an
   admission record for the selected child ending in pre-dispatch rejection yields
   `not_applied`. The same call ID in a different submission refuses. A final append
   transaction for the child's saved key yields `applied`. A reservation for that key leaves
   it held. Document their required original fields with one accepted and one rejected example
   each. The authorized operator attests the export came from that authority. A digest detects
   changed proposals and does not authenticate a self-authored file. An installation without
   such a source cannot resolve this class. Parse a bounded local file (64 KiB, one JSON
   object, strict keys, no duplicate members) before the commit. Neither Session code nor a
   scheduler worker consults an external system. This keeps verification usable offline and
   prevents a “check” from re-running an unsafe tool.

3. **Separate the effect fact from the model result.** A verified call in the
   absent/default-empty, intent-less class has no historical winner to publish, whether or not
   a memo key survives. Commit its checked disposition and original call binding, then settle
   the *same* child as failed-with-result. Use one fixed correlated error, “The operation was
   not applied.” or “An effect was recorded. The original tool result is unavailable.” A
   verified effect never becomes invented success. Preserve independently validated retained
   progress according to its supported projection. An unbound nonempty progress document
   refuses. Flags carry no new controls, timing or accounting. Store no guessed intent,
   arguments, invoke key or attempts. The original memo key, when present, stays private.

   The existing v1/v2 receipt reader requires a nonempty key, and ordinary interrupted
   receipt2 needs prepared intent. Keep both checks. For this class alone introduce a closed,
   versioned noninvoking settle checkpoint referencing the private decision and freezing the
   validated retained projection in that commit, and a distinct closed result-entry data
   variant for a verified failure. Settlement is the sole entry writer. Store the call and
   verified disposition in that variant plus validated retained fields needed for
   deterministic projection. Derive and check the fixed error and terminal reason from it,
   with exactly one model projection and one entry reference from the child. Never let the
   audit stand in for a missing entry. Keep the existing `nativeToolOutput` and
   `nativeToolReceipt` readers strict. On the first new verifier decision, include a versioned
   feature marker in the same commit as the audit, including when preserving a receipt.
   Earlier C2 code cannot enforce a decision family it does not recognize after a reblock.
   Older product openers reject unknown header members. New openers validate the marker and
   recognize the new checkpoint for the same task identity. Validate the marker as storage
   format, outside the immutable catalog comparison, so the healthy drained owner can
   subsequently resume. Preserve every existing header value and the offer. Keep the marker
   after settlement because entries and audits outlive tasks. Consumers must recognize the
   variant through the shared entry/round validation, including failed-child reconciliation,
   inspection, completed observation, next request, fork/history and CLI. Receipt-backed cases
   always use the existing settle form.

4. **One commit owns the decision.** Use the product control lease, SQLite path ownership and
   the existing Session transaction line. An existing healthy scheduler must pause and drain,
   a sealed/failed owner refuses. Read and detach the selected evidence without seeding a
   document. On the committing line first check the nonce winner, then compare the captured
   header, source, applicable documents, graph, reservation and selected evidence again before
   the first write. A changed target returns `stale`, including a receipt appearing after the
   evidence was read. A new request must reclassify the actual winner. In one batch write a
   private conversation-scoped verification audit and move the child to its designated settle
   checkpoint. For receipt migration leave the document and its revisions untouched. For
   verified failure preserve the original absent/default-empty distinction until normal
   retirement. Keep C2's private audit version readable. Make its second-decision fence and
   the new fence consult both decision families. Existing retry keeps its separate nonce
   namespace and ANY-receipt fence. Also refuse retry of an already verified task on a
   validation reblock, including when its old receipt was absent. An independent, explicitly
   authorized DE10 retry creates a new attempt and can duplicate an effect. The verifier never
   calls it. Serialize a competing retry, abort, late receipt, close and resume on existing
   authority. No newly created attempt, replaced parent slot or intermediate runnable
   `call`/`execute` is allowed.

5. **Acknowledge the stored winner.** Return only `{task_id, decision}`, with `decision` equal
   to `receipt`, `not_applied` or `applied`. Persist a closed, versioned record in a
   conversation-scoped verification document keyed by nonce. Store the operation, nonce,
   proposal digest (including witness identity and disposition), source/round binding,
   disposition, and binding to the selected receipt/projection or verified failure. Keep
   paths, keys, evidence identities/digests and private arguments out of public inspection,
   messages, logs and provider requests. Keep the external export outside the product store.
   Same conversation/operation/nonce and identical proposal return the original decision,
   optionally without a profile. The same nonce with another task or proposal returns
   `conflict`. Replaying an external-witness proposal takes the same export. Another nonce
   cannot decide the task twice. Cancellation waits for admitted work to release its lease. An
   uncertain commit returns no guessed ACK. Reopen and repeat the proposal.

   Before settlement, check the actual pending or crash-persisted running checkpoint plus the
   exact receipt incarnation/value or verified-decision binding. After settlement validate the
   child, entry ownership and exact v1 projection, v2 carrier or verified-failure variant.
   After a genuine abort/fault allow only decision acknowledgement on the matching terminal
   identity, with no promise of settlement. For a C2-style validation reblock, a
   receipt-backed ACK requires the unchanged actual receipt identity and full value.
   Unknown/mutated states refuse `incompatible`. A replay never repairs or unblocks them.
   Fresh refusals and nonce replay must leave entries, task rows, document revisions, counters
   and allocations unchanged. Use the existing fixed-error CLI convention (0 ACK, 1 policy
   refusal, 2 invalid syntax).

## Worker runs and acceptance

Each run first demonstrates its missing behavior on the preceding revision. Run state-machine
cases on Memory and SQLite. Memory uses fresh Session/owner instances over retained test
storage for ownership and replay. Physical persistence and process death require SQLite. In
crash tests gate the exact transaction, record that the hook fired, signal the child PID and
block inside the hook until SIGKILL takes effect. Verify signal exit and reopen from a new
process. [Deterministic kill example](../../tests/durable/test_initial_submission_identity.py)

| Order | Work for one run | Observable acceptance |
| --- | --- | --- |
| **DE13d** | Add a pure, read-only classifier shared by maintenance preflight and commit. Assemble the old producer/reader matrix. | Real DE12 `df5c3137` and B `a069a8a8` stores on the pre-invoke/post-effect cuts yield the same action with zero/one independent applications. Include B sequential pre-intent, reporting loss, settle-parser refusal and failed-block-write still running. Distinguish original public stores from typed controls for empty, null-intent receipt, wrong-key, malformed and newer documents. Preserve current v3 downgrade refusal. Use mutually compatible archived writers/readers for a genuine historical parser case. Reclassify on both backends and cold SQLite reopen. Compare all records/revisions and invocation counters before and after. |
| **DE13e** | Deliver the witness-free SDK/CLI operation, private first-winner audit and receipt-preserving migration. Keep C2 interoperable. | For actual bound v1/v2 receipts, with or without a frame intent, preserve full receipt, document identity, revision and timestamp. Include the legal null-intent/memo match, absent/mismatched memo, differing frame intent, valid receipt with irrelevant corrupt progress, and opaque/empty negatives. On both stores verify one settle, one correlated entry and ordinary control handling. SIGKILL immediately before decision COMMIT and after COMMIT before ACK. Cold identical replay must respectively perform one decision or acknowledge the existing one. Under a changed catalog a receipt carrying `terminate`, alone or beside a nonterminating result, refuses at admission without writes; with the saved catalog it settles once; alone it ends the run, while beside a nonterminating result the run continues and the next provider request carries both results once. |
| **DE13f** | Implement the two witness readers, exact attempt binding, and the closed verified-settle/entry variant through all readers. Exercise it through the scheduler before exposing witness admission. | Use a read-only admission journal and an independent effect ledger populated at the original call boundary. Drive both dispositions, including keyless pre-dispatch and a recorded effect with lost result. Loose IDs, missing rows, unclosed negatives, wrong key/store/root, altered evidence, unbound progress and contradictory receipts must fail. On both stores prove old product openers refuse a marked store without writing, while new openers can read an unmarked store. Prove one failed child with one correlated error and zero old-key calls. Parse and project after reopen. Corrupt the actual checkpoint, entry and terminal link separately. Every consuming path refuses. Old entries round-trip unchanged. |
| **DE13f2** (remaining DE13f work, before g) | Carry the private verified decision into the closed settle checkpoint and result-entry variant from decision 3. Exercise it through the scheduler on both backends. | Deliver the remaining DE13f child, correlation, no-reinvocation, reopen, corruption and old-entry cases above. Cover failed-child reconciliation, inspection, completed observation, next request, fork/history and CLI. Keep public witness admission closed until g. |
| **DE13g** | Enable verified decisions through the same SDK/CLI operation. Complete atomic revalidation, cross-operation conflicts, ACK replay and lifecycle integration. | Race equal/different nonces and evidence, C2, retry, abort, late receipt, caller cancellation and live resume. Assert one winner or an unchanged hold on both backends. Inject before-commit failure and commit-before-ACK loss. Under a changed catalog an unstarted later sequential slot refuses at admission and at resume, and no tool runs. Physically kill SQLite at both decision boundaries, after settle reservation, before entry COMMIT and after entry COMMIT before parent continuation. Reopen twice. Validate the original nonce before/after settlement, after fault/abort, and on supported reblock. No duplicate audit, entry, accounting, prep, invocation or effect. |
| **DE13h** | Prove parent acceptance through old public stores, current SDK/CLI, and the existing 1.5 comparison. Document the two repair paths and permanent hold. | Join historical pre-invoke and post-append fixtures to current resume. Require exactly one correlated interrupted/error result, unchanged original call/effect counts (zero or one original append), next provider sees the result once in the closed round and completes, repeated resume/reopen adds nothing. Drive keyless and keyed verified cases end to end. A changed/missing tool never runs and a new tool cannot enter the saved offer. Unprovable and contradictory rows remain held through repeated ordinary resume. Compare task/entry/document/revision and independent prepare/invoke/application/provider ledgers, including a healthy unrelated control. Run privacy, v1/v2, C1/C2, retry-successor and restart-limit regressions. |

## Status

**DE13d delivered** (classifier and matrix). `historical_evidence.classify` is
the one read-only classifier; C2's preflight and its committing line both call
it through `adjudication_policy.decide`. It returns `decided`, `receipt`,
`pre_intent_receipt`, `receipt_held_needs_repair`, `interrupted`, `witness`
(`keyed`/`keyless`) or `route` (`c1`/`settle`/`other`), and refuses a broken graph
with the fixed codes. [Matrix](../../tests/durable/test_historical_evidence_matrix.py)
reclassifies every case on SQLite, a cold SQLite reopen and a Memory copy with
records, revisions and invocation counters unchanged.

**DE13e delivered** (witness-free verification). `verify_blocked` /
`pipy durable verify-blocked` migrates the `receipt` and `pre_intent_receipt`
classes to the ordinary settle checkpoint with the receipt untouched, writes a
private verification audit and the header marker in the same commit, and
replays by nonce. `changed_frontier` is the one changed-catalog frontier
predicate of the maintenance admission and the resume preflight.
[Tests](../../tests/durable/test_verify_blocked.py) run on Memory and SQLite,
SIGKILL before and after the decision COMMIT, the actual B→DE12 version 2
receipt and the CLI.

**DE13f1 delivered** (private witness readers and attempt binding). The
[journal and ledger tests](../../tests/durable/test_verification_witness.py)
record the full join before rejection or in the effect transaction. After a
fresh Memory or SQLite open, changing any field of that join refuses. The
effect test uses a typed lost-intent control over an actual reporting failure.
The [archived B producer](../../tests/durable/test_verification_witness_legacy.py)
records its original keyless rejection, with no request ID and no tool calls.
The [DE13d opener](../../tests/durable/test_verification_marker_open.py)
accepts the unmarked control and refuses the marked store without writes on
both backends.

**DE13f2 implemented** (private scheduler settlement and readers).
The [settlement tests](../../tests/durable/test_verified_settlement.py) take the
DE13f1 journal rejection and committed effect through the same child on Memory
and SQLite. They check the next request, a cold completed view, fork history,
SQLite CLI output and the original prepare, call and application counts.
Separate checkpoint, entry and terminal-link damage refuses. Existing fact1
and receipt2 controls remain in the
[reader matrix](../../tests/durable/test_tool_fact2_reader_matrix.py).
DE13g owns witness admission, cross-operation replay, race and process-death
evidence. DE13h owns the historical end-to-end comparison.

**DE13g implemented** (public admission and recovery). The same SDK and CLI
operation accepts both original export formats. The [public admission
tests](../../tests/durable/test_public_witness.py) race proposals, retry, C2
and resume on retained Memory and SQLite stores. They exercise cancellation,
a changed run/abort/late receipt, rollback, reply loss, fault, validation
reblock and the unstarted sequential slot. The [SQLite process
cuts](../../tests/durable/test_public_witness_crash.py) stop the writer before
and after decision COMMIT, after settle reservation, and on both sides of
entry COMMIT. Two cold opens recover one audit, one result and the original
invocation and application counts.

**DE13h implemented** (parent acceptance; no runtime change). The
[acceptance tests](../../tests/durable/test_de13_acceptance.py) take actual
DE12 and B stores, cut before invocation and after the append, through the
CLI decision on SQLite and the SDK decision on Memory to ordinary resume.
Each ends with one correlated interrupted result, zero or one original
application, and the round's other call running once. The next request
answers both calls once, and a second resume or reopen writes nothing. The
current producer's original journal (`keyless`) and effect ledger (`keyed`)
do the same with their fixed errors. While the round still has a call to
start, a missing, revised or added tool refuses without writes. A verified
settlement with no call left to start and no `terminate` continues under an
added tool, and the saved offer never grows. The B pre-intent store, an opaque receipt and a
contradictory export stay held through repeated resume and reopen. Every
record, revision and counter and the independent ledgers stay unchanged
while an unrelated healthy run completes. The privacy, v1/v2, C1/C2,
retry-successor and restart-limit regressions ran unchanged
(`test_tool_adjudication*`, `test_tool_interrupted_*`,
`test_tool_fact2_reader_matrix`, `test_restart_limit_*`), as did the 1.5
comparison (`test_interrupted_comparison`).
[Repair paths and permanent hold](../durable-adjudication.md#repair-paths-and-the-permanent-hold-de13h)

Decisions taken in DE13h:

- **Acceptance only.** Every criterion already holds on the d–g code, so
  the slice adds tests and documentation. Disabling the catalog comparison
  makes the changed-tool and B pre-intent cases fail, so the tests detect
  that regression.
- **Two repair paths.** C2 `adjudicate_interrupted` repairs an intact
  prepared intent. `verify_blocked` with an original export repairs an
  intent-less call. Witness-free `verify_blocked` preserves a receipt and
  is no repair. A committed decision replays by its nonce and another
  route (C1, settlement) recovers on its own. Everything else is the
  permanent hold.
- **The actual B pre-intent call is a permanent hold.** Its original journal
  binds under the saved catalog (DE13f1). But B saved the sequential tool as
  unsupported, which no current registry reproduces, and its sibling never
  started. Admission and resume refuse `incompatible`. The keyless and keyed
  verified cases therefore use the current producer's original journal and
  effect ledger (the DE13f1 sources). No archived producer leaves a keyed
  intent-less frame without a receipt.
- **The healthy unrelated control has two parts.** The round's sibling
  `later` runs exactly once after a decision. A separate healthy run in the
  same process completes between held resumes, and the held store and its
  ledgers stay unchanged.
- **Interfaces.** SQLite decisions run through the CLI in a separate process
  and Memory decisions through the SDK. The historical stores exist only as
  SQLite. Memory gets a copy of their current records, as in DE13d.
- **Pi comparison unchanged.** `interrupted-tool-continuation-v1` keeps the
  shared projection; the pipy-only items above get no fictional parity case.
- **Parent rows stay with the coordinator.** The plan/evidence rows that
  `coverage.json` pins and the DE13 unparking are the coordinator's
  acceptance step after the integration gates. This slice edits neither.
  The acceptance close-out of 2026-12-10 made both edits; see
  **DE13 accepted** below.

**DE13 accepted (2026-12-10, on branch evidence).** Each run's acceptance in the table above
was checked against main at `98e33888`. The files named in the status
paragraphs, with `test_tool_recovery_historical_holds.py` and the 1.5
comparison `test_interrupted_comparison.py`, ran together: 233 passed.
The evidence ledger and `coverage.json` record DE13 as `LANDED` with
bounded native evidence, and the delivery plan no longer lists it as parked.
Decisions:

- **No runtime change.** No criterion failed, so the acceptance only
  records evidence.
- **Formal with the integrated gate.** The coordinator's `just test-full`
  and pinned reference chain on the integrated revision run before the
  push; the record lands only with them.
- **P21 stays OPEN.** DE13 closes its own cells; P21 still needs the DE16,
  DE24 and DE31 nested-call and cleanup evidence named below.

**DE13g decisions**

- Accept a file path in both interfaces. Detach the bounded export once under
  the product lease so changing a file during the call cannot substitute a
  new proposal. Compare its source, record ID and digest on replay. The digest
  covers its terminal state and attempt. Match the attempt to the original
  submission and seed again, allowing that run to have since ended. Check the
  stored proposal before reporting a conflict. An unreadable audit cannot
  establish a different winner.
- A supported validation reblock has lost its settle frame. Acknowledge it
  only when its saved nonce memo, exact receipt absence/incarnation, round,
  retained fields and audit still bind the same frozen failure. This permits
  a decision-only reply without writing a replacement checkpoint. A retry of
  a blocked task also checks the verification audit because a witness may
  have decided a task whose receipt never existed. A surviving nonce memo
  without its audit refuses. After settlement, another entry claiming the
  same assistant/call slot invalidates the ACK even if its writer differs.
- An injected storage failure after draft allocation uses the existing
  rollback semantics. Memory can consume an unused document ID while every
  record and revision rolls back. Policy refusals and nonce replay allocate
  nothing.

Decisions taken in DE13f2:

- Keep the existing tool definition and scheduler phase. Within v1 `settle`,
  the closed `{phase, version, nonce, failure}` form has its own decoder.
  A private task memo repeats the nonce so replacing the checkpoint with
  `call` or `execute` cannot dispatch the decided child. Normal task retirement
  clears this memo. Neither form changes the original call-key memo.
- The private decision stores the source task, round, witness identity and
  digest, disposition, receipt absence or empty incarnation, and a fingerprint
  of the frozen failure. Settlement reads the actual frame and writes
  `nativeVerifiedFailure` once. The result retains only the original model input,
  tool name, disposition, and bound output, details and diagnostics.
- The public model message needs a pipy-owned request ID. Derive it from the
  assistant entry ID and provider call ID, which together identify the slot and
  survive reopen. The child error carries the fixed message and
  `detail: {reason: "verified", decision}` so readers can check the terminal
  link independently. Completed messages have no execution duration or full
  historical tool output. The normal receipt decoders keep their existing domains.

- A parent abort after staging uses the same settlement and result entry. The
  decision predates the abort, so closing the round must preserve its fixed
  correlated error. Both marked tasks retain their abort flags. Only a
  verified failed result on that marked pair qualifies for this case.

Decisions taken in DE13f1:

- Split at the first persistent write. The source format and graph join can
  be tested independently. The checkpoint, entry and every consuming reader
  need to ship together to keep a verified result readable after reopen.
- The [record table](../durable-adjudication.md#reading-an-original-witness-export-de13f1)
  fixes the two supported v1 source formats. The effect ledger's final
  negative explicitly closes all writers and covers all effects. A keyless
  negative requires the original journal. The journal's pre-dispatch state
  precedes the execution epoch, so nonempty execution progress contradicts it.
- Match the seed entry fingerprint as well as its ID for every source. This
  also binds the historical root when a store predates submission IDs.
  For a stored run, require its own first placed input and current owning
  generation. A continue without a seed entry cannot establish this join.
  A live or ended descendant defeats leaf-only verification. A memo key
  shared by two tasks makes an effect record for that key ambiguous.

Decisions taken in DE13d:

- **Decision check before the frontier.** An existing audit naming the task is
  `decided` whatever the frontier (settle, terminal or a validation reblock), so
  no later operation can apply a second decision. Any other non-blocked frontier
  is a `route`, without graph checks: its own recovery owns them.
- **`decided` needs exactly one validated winner.** Two audits naming one task
  are an ambiguous winner and refuse `incompatible`, in the classifier, in the
  C2 second-decision fence and in C2 nonce replay alike. An audit names a task
  by its proposal's integer `task_id`; audits naming other tasks are ignored,
  even with a malformed key or extra fields, while an audit without a readable
  `task_id` may be this task's decision and refuses. The C2 winner check now also
  binds an intent-less saved source frame's `call` to the task. The classifier
  validates the audit naming the task with the C2 nonce winner check; an audit it cannot validate
  refuses `incompatible` instead of reporting a decision.
- **The graph check includes the frame call and the target slot.** An intent-less
  frame whose `call` differs from the task input, or any result entry already
  claiming the child (by task, by the slot's assistant and call ID in either
  carrier, or as a result of this round correlated to the same call), refuses
  `incompatible`. Nonempty retained progress of an intent-less call must name its
  call and the memo key (none for a keyless call), or the `witness` class refuses. The
  `interrupted` class also runs C1's saved-intent/progress/counter validation and
  the owned-work check, so unbound progress refuses before any class is reported.
- **A carrier must be the only one.** The capture also records every competing
  receipt or progress document: any at the session or any conversation scope, a
  keyed (malformed) address or extra document under the child, and one under
  another task whose payload names the child's call. Any such carrier makes the
  receipt `receipt_held_needs_repair` and progress-dependent classes
  `incompatible`; one appearing between preflight and commit is `stale`.
- **Retained progress is read opaquely.** Its document version is checked only by
  the classes that use it, so a newer progress document cannot hide a `route`.
- **The memo key is independent authority for every receipt class.** A memo that
  is present but not a nonempty string (including JSON null) refuses before any
  receipt is classified. A prepared
  receipt or intent whose key differs from the child's `pi.tool.call-key` memo is
  held (receipt) or refused (`incompatible`, intact intent). Real producers derive
  the key from that memo, so no actual store changes class.
- **The unknown-document-version check moved after the graph.** C2 previously
  returned `receipt_held_needs_repair` before verifying the graph; the table is
  applied after it, so a broken graph now refuses first.
- **C2 maps the classes without new behaviour.** `receipt` stays C2's `receipt`;
  `pre_intent_receipt` and `receipt_held_needs_repair` stay
  `receipt_held_needs_repair` (C2 records only a prepared authority); `decided`,
  `witness` and `route` stay `not_supported`. Migration of the null-intent class
  is DE13e's.
- **The genuine parser case is B writer → DE12 reader.** No archived B reader
  refuses a receipt any archived writer produced, and a current store is refused by
  B as a v3 downgrade. Archived B writes a version 2 receipt for an invalid result
  and is cut after that commit; archived DE12, whose settle handler is the same
  code, cannot parse it and blocks with a null intent. Both open each other's
  stores. That store classifies as `receipt`.
- **The changed-catalog frontier predicate is not part of DE13d.** The classifier
  keeps C2's existing catalog admission; DE13e owns the shared predicate and its
  acceptance.
- **Memory runs over a copy.** Historical stores exist only as SQLite. The Memory
  case copies their current records into a fresh `MemoryStorage` and must
  classify identically.

Decisions taken in DE13e:

- **A family of its own, the C2 record shape.** The verification audit
  (`pipy.operator.verification`, version 1, conversation scope, keyed by nonce)
  stores `version`, `action: "verify"`, `proposal: {task_id, witness}`,
  `source`, `authority` (the receipt's intent, or null), `decision: "receipt"`,
  the receipt binding (document identity, version, digest, projection) and the
  round. So C2's existing winner validation (source, graph, preterminal receipt
  identity, settled projection or carrier, decision-only ACK after abort or
  fault) applies unchanged; C2's audit version stays readable. DE13f/g fill
  `witness` with the proposal's witness identity and disposition. A
  witness-free replay of a nonce whose stored proposal names a witness is a
  `conflict` (another proposal).
- **One fence over both families.** `decisions` scans both; the C2 nonce
  winner, both second-decision fences and the classifier's `decided` require
  exactly one validated decision across them.
- **The marker is written with the first verifier decision.** The header gains
  `verification: 1` in the decision commit (also for a preserved receipt). The
  opener accepts only that exact integer; the catalog identity excludes it, so
  a drained owner keeps its catalog and resumes. DE13f proves old openers
  refuse it; the member is already unknown to them.
- **A witness is refused for now.** The SDK takes `witness` and refuses any
  non-null value `not_supported` after syntax validation and before reading the
  store; the CLI gets `--witness` with DE13g. No unvalidated witness format is
  frozen here.
- **Class mapping.** `receipt` and `pre_intent_receipt` migrate;
  `receipt_held_needs_repair` keeps its code; `interrupted` (C2's path),
  `witness`, `route` and a fresh nonce on `decided` refuse `not_supported`.
- **A null-intent winner binds through its receipt.** Before settlement the
  settle key is compared with the stored receipt's key (equal to a non-null
  authority's key), and a null authority requires an intent-less source frame.
- **The commit line rechecks the decision kind.** It reclassifies and compares
  the kind, not the synthesized value (a C2 interruption carries a timestamp).
- **The whole predicate lands now.** `changed_frontier` refuses, under a changed
  catalog only, a slot without a task or entry, a recorded `terminate`
  (`terminate_index`) and a projected one: the valid current-version receipt of
  any nonterminal child of the round, the target included. An invalid receipt is
  no projection; its own class holds it. C2 thereby refuses a terminate receipt
  under a changed catalog it used to admit. DE13g still owns the unstarted-slot
  acceptance.
- **The profiled CLI opens the configured agent.** Like
  `adjudicate-interrupted`, `verify-blocked` with a profile opens the agent a
  run would open, because its extension and MCP tools are part of the current
  catalog the admission compares with the saved one; without it every such
  store would look changed and a valid terminating receipt would refuse.
  Activation runs no tool, hook, prepare or provider call. Profile-free replay
  opens no agent. (Review round 1 asked to skip the agent; round 2 showed
  that breaks the catalog. The catalog wins.)
- **Replay checks the stored binding before decoding.** The live receipt's
  document identity and digest are compared with the audit before it is
  parsed, so a replaced receipt refuses `incompatible`, for C2 too.
- **The no-write guarantee covers the operation, not the open.** The SDK and
  CLI open the store with the ordinary writer opener, whose existing startup
  repairs (a stranded run's submission, legacy retry links) every writer
  applies, C2 included. A separate repair-free maintenance opener would let a
  decision run on an unrepaired store, so it is not added; the docs state the
  open effect (review round 4).
- **Retry is unchanged.** Its ANY-receipt fence already refuses a migrated
  task; the test pins it.
- **Memory through the product seam.** The Memory cases run the real product
  SDK over retained `MemoryStorage` by replacing only storage creation, as the
  DE18a tests do. The terminate cases change the catalog by unregistering
  `later`; the beside case orders `later` first so its nonterminating result
  is recorded before `keyed` blocks.

## Pi comparison and parent closure

In Pi durable 1.5.0 (`f9a26365568127461c47a07a37dcb42c140a3ac5`),
`packages/durable/src/harness/tool.ts` defines `ToolTaskCheckpoint` with `call` and `execute`.
Its version migration adds the model input tag to v1 and passes the checkpoint through. A
`beforeTool` block is a rejection during `call`. Pi has no native-pipy historical blocked
checkpoint, receipt-repair command or operator nonce to replay. For recovered `execute`,
`cutOffTooOften` takes the restart-limit ending first. Otherwise `run` is reached only when
saved and current replay policies both say safe. The other path calls `settleFromSlot` with an
interrupted error, using saved slot progress and applicable after-hooks. `settle` appends the
model result and `generation.ts:finishToolRound` handles round continuation. These are source
observations at the pin.

Use the actual shared projection of `interrupted-tool-continuation-v1` (safe/same,
unsafe/same, safe/missing and safe/limit). Preserve its declared differences in cut/ACK,
timing, counter semantics, graph, error text and private carriers. Native migration, operator
evidence, keyless failure, no-hook maintenance, transactional ACK replay and refusal of
unreadable historical stores are **pipy-only**. Do not feed a fabricated pipy blocked frame to
Pi or register a fictional parity case. [Pinned comparison](../durable-reference.md) ·
[Comparison contract](../../scripts/durable_reference/interrupted_values.py)

No new dependency is required. The closed record readers, canonical fingerprint and Session
transaction use facilities already in the repository.

DE13 is accepted under this rule on branch evidence (2026-12-10); the
integration gates of the rule run on the integrated revision before the
push, and a failing gate withdraws the acceptance. The rule: the coordinator may unpark and accept **DE13** once d–h have delivered the evidence above,
including the fail-closed class and a cold public continuation, and the integration gates
pass. Wire the parent plan/evidence rows, coverage and Unreleased notes to those results.
DE13a/b/c1/c2 retain their existing evidence. Whole **P21** still needs its DE16, DE24 and
DE31 ownership, nested-call and cleanup evidence. A permanently unverifiable historical call
is a supported held outcome, never permission to rerun an unsafe operation.
