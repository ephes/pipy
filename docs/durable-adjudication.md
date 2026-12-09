# Explicit historical tool adjudication and verification

An old blocked tool may have applied an effect even when it has no saved result.
`adjudicate_interrupted` explicitly ends that uncertain attempt without invoking
it again. It acknowledges a committed decision; it does not claim success,
completion, an absent effect or a provider answer. Ordinary automatic resume
continues to hold historical blocked records. Use `verify_blocked` to preserve
a valid stored receipt. For an intent-less leaf with an absent or empty receipt,
the same operation can verify an original journal or effect-ledger export.
Both decisions leave settlement to a separate resume.

## SDK and CLI

Open the existing product store with its matching workspace and provider profile.
Use the task ID reported by passive inspection and a new 32-character lowercase
hexadecimal nonce. Keep that nonce for acknowledgement recovery:

```python
from uuid import uuid4

nonce = uuid4().hex
ack = await product.adjudicate_interrupted(task_id, nonce=nonce)
# ack.to_tree(): {"task_id": task_id, "decision": "interrupted"} or "receipt"
result = await product.resume()  # A separate authorization to continue.
```

```bash
pipy durable adjudicate-interrupted --store ./run.sqlite --workspace . \
  --provider openai-codex --model gpt-6.1-sol \
  --task 8 --nonce 0123456789abcdef0123456789abcdef --format json
pipy durable resume --store ./run.sqlite --workspace . \
  --provider openai-codex --model gpt-6.1-sol --format json
# Read-only recovery of the same committed decision needs no profile:
pipy durable adjudicate-interrupted --store ./run.sqlite --workspace . \
  --task 8 --nonce 0123456789abcdef0123456789abcdef --format json
```

IDs are illustrative. CLI acknowledgement is always the bounded JSON object,
including with `--format text`; it never implicitly resumes. Exit 0 means the
decision was acknowledged, exit 1 is a fixed operation refusal, and invalid
arguments exit 2. Refusals print `Durable command unavailable: <code>` without
private payloads. The SDK raises `DurableProductError` with the fixed `code`.

Fresh admission requires a matching profile. Profile construction may read
credentials from the environment, AuthStore or models.json; the decision does
not use or refresh them and invokes no provider. Actual material and transport
checks remain at the next PREPARE/request. Same-nonce winner replay can omit the
profile; a supplied profile with a different selection is still `incompatible`.
No winner without a profile is `profile_required`, not fresh authorization.

## Evidence and refusals

Only a supported model-owned blocked child in a valid waiting tools round is
eligible. Parent, CID, call, key, saved offer, slot, prefix and later-control
checks remain mandatory. Abort, background, nested synthesis ownership and
retained terminate restrictions remain closed. A reason such as `invalid_result`
does not distinguish a tool failure from reporting infrastructure loss.

| Actual receipt evidence | Decision |
| --- | --- |
| No document, with intact saved prepared intent | Commit an uncertain interrupted receipt. |
| Known exact default-empty document, with intact intent | Explicitly replace that empty default with an interrupted receipt. |
| Supported valid receipt with matching non-null intent | Preserve the actual first winner and return `receipt`. |
| Opaque, newer, malformed or mismatched receipt | `receipt_held_needs_repair`; preserve it unchanged. |
| Absent/default-empty receipt and no intact intent | `not_supported`; no fabricated preparation or key. |

A valid first winner keeps its complete saved value and counters even if current
progress or restart metadata is invalid. New synthesis instead requires strict
matching progress, preserves its output/details/diagnostics and validates current
restart metadata. Missing counters remain null. This supplies no cumulative
restart policy or exactly-once effect guarantee.

Missing/changed current tools can admit only this noninvoking decision. Every
other unresolved state must satisfy the existing C1 noninvoking recovery rules.
Under a changed catalog every call of the round must already have a task or a
result, and no result of the round, recorded or projected from a valid stored
receipt (the target's included), may ask to `terminate`: an unstarted call
would start from the saved offer, and the run end after a `terminate` selects
its hooks from the current registry. Such a round refuses `incompatible` before
any write, in adjudication, verification and resume alike (one predicate);
restoring the saved catalog releases it.
For C2's decision, a pre-intent target refuses; verification can migrate a
supported null-intent receipt under the same rules. Old provider requests,
other blocked work and mixed rounds still requiring safe replay refuse either
way. Restoring the original catalog is a control.
The next request keeps only unchanged current capabilities from the saved offer,
in saved order; new tools cannot enlarge authority. C2 does not rewrite the
header; the first verification adds its `verification` marker (below).

## Ownership and nonce recovery

The product control lease pauses and drains an already opened healthy scheduler;
it does not open one merely to decide. Failed or unopened cached owners refuse
`closed`. Capture and revalidation use the same Session line. One atomic commit
writes a separate private conversation audit, preserves or installs the actual
receipt, and moves the same child to settlement. Existing settlement alone
produces the tool entry; the audit is not another result carrier.

Same nonce and proposal recover the decision. A different task with that nonce
is `conflict`; a second nonce cannot apply a second decision. Authority changed
between capture and commit is `stale`. Retry has a separate nonce namespace and
retains its ANY-receipt fence and NEW-attempt meaning. If a retry-successor root
is involved, later resume still requires its existing `DurableRunSelection` or
CLI `--task <successor> --resolution-nonce <retry-nonce>`.

Acknowledgement recovery validates actual state: the still-present receipt
before settlement, the single actual receipt2 carrier after v2 settlement, or
the normal output/call/key projection after v1 settlement. After a real scheduler
fault or abort it acknowledges only the recorded decision. A supported validation
reblock also needs the unchanged receipt document identity and full value.
Unknown, replaced or corrupted bindings refuse `incompatible`; replay does not
clear a block or permit execution. Caller cancellation does not detach an
admitted commit or release its lease early. Uncertain commit failure produces
no invented acknowledgement.

Audit authority, prepared arguments, workspace, keys and fingerprints stay
private. Inspection, completed messages, CLI output and provider requests do not
export them. The existing fact1, fact2 and canonical formats remain unchanged.

## Evidence classes (DE13d)

One read-only classifier decides the evidence class for the preflight and
again on the committing line. It never writes, invokes or resolves a tool.
Inspection and open stay passive; nothing classifies a store on its own.

| Class | Stored evidence | C2 answer | `verify_blocked` answer |
| --- | --- | --- | --- |
| `decided` | An explicit decision audit (either family) already names the task, on any frontier | Replay by nonce; a new nonce is `not_supported` | The same |
| `route` | Not a pending blocked checkpoint: running execute (C1), settle, other | `not_supported` | `not_supported` |
| `receipt` | Supported receipt with prepared intent bound to call, key, memo, declaration, workspace and result | `receipt` | `receipt` |
| `pre_intent_receipt` | Supported null-intent receipt, intent-less frame, key equal to the child's memo | `receipt_held_needs_repair` | `receipt` |
| `receipt_held_needs_repair` | Any other nonempty receipt, an unknown document version even with `{}`, or a competing receipt at another address or scope (including another task's, naming this call) | `receipt_held_needs_repair` | `receipt_held_needs_repair` |
| `interrupted` | Absent or exact `{}` receipt, intact prepared intent | Commits the interrupted receipt | `not_supported` (C2's path) |
| `witness` (`keyed`/`keyless`) | Absent or exact `{}` receipt, intent-less frame | `not_supported` | A bound original witness acknowledges `not_applied` or `applied`. A missing export refuses `not_supported`. Binding failures use the codes below. |

Which checks refuse depends on how far the classification gets:

- **Every class:** an unreadable decision audit, or an audit naming the task
  that does not validate as the single winner, refuses `incompatible`.
- **Blocked frontier, before any receipt is read:** a graph or round that
  changed since capture refuses `stale`; a broken graph refuses `incompatible`.
  That includes a frame call that differs from the task, a result entry already
  claiming the child, a changed catalog with a sibling still to replay, and a
  present call-key memo that is not a nonempty string.
- **A stored receipt:** checks of the receipt itself (its call, result, key,
  agreement with the memo, declaration, workspace, version, and that no receipt elsewhere in the
  store competes with it) never refuse; a receipt
  that fails them is `receipt_held_needs_repair`. Retained progress and restart
  counters are not read, so invalid synthesis-only progress cannot defeat a
  valid receipt.
- **Absent or `{}` receipt:** for `interrupted`, a memo that differs from the
  intent key, owned work, and misaddressed, duplicate or unbound retained
  progress refuse `incompatible`. For `witness`, nonempty retained progress must
  name the call and the memo key (none when keyless), or it refuses
  `incompatible`.

No refusal writes. Actual DE12 and B stores classify the same with zero or one
application; their pre-intent sequential call is `keyless`, and B's version
2 receipt that DE12 could not parse is `receipt`.

## Verifying a stored receipt (DE13e)

`verify_blocked` is the evidence-only maintenance operation for a historical
blocked call whose stored receipt already holds the first winner. It runs no
historical tool call, prepare or hook, starts no scheduler, sends no provider
request and changes no offer:

```python
ack = await product.verify_blocked(task_id, nonce=nonce)
# ack.to_tree(): {"task_id": task_id, "decision": "receipt"}
result = await product.resume()  # A separate authorization to continue.
```

```bash
pipy durable verify-blocked --store ./run.sqlite --workspace . \
  --provider openai-codex --model gpt-6.1-sol \
  --task 8 --nonce 0123456789abcdef0123456789abcdef --format json
```

Profiles, nonces, exit codes (0 ACK, 1 fixed refusal, 2 invalid arguments),
ownership, cancellation and replay follow the adjudication rules above. With a
profile the CLI opens the configured agent, as a run does, so extension and MCP
tools count in the catalog comparison. That startup runs extension activation
code and can start or connect to configured MCP servers before the store is
read, also when the decision then refuses. Profile-free replay opens no agent. The
operation accepts the `receipt` and `pre_intent_receipt` classes, with or
without a frame intent. One commit writes a private, nonce-keyed verification
audit (`pipy.operator.verification`, a family of its own) and moves the same
child to its ordinary settle checkpoint; the receipt document, its identity,
revisions and timestamp stay untouched. Ordinary settlement then appends
exactly one correlated result entry under the round's normal control
semantics. The same commit adds the header member `verification: 1`: product
openers that predate it refuse the store instead of deciding the task again,
and current openers validate it as storage format, outside the catalog.

Both decision families form one fence: a task named by any C2 or verification
audit is decided, a second nonce of either operation refuses `not_supported`,
and two audits naming one task refuse `incompatible`. A held receipt (wrong or
missing memo, a null intent beside a prepared frame, a frame intent that
differs, an opaque, malformed or newer document) refuses
`receipt_held_needs_repair`; invalid retained progress beside a valid receipt
does not matter. The interrupted class stays C2's. Verification of an
intent-less child with an absent or default-empty receipt requires its
original witness export. Omitting it refuses `not_supported`.
A refusal of the operation writes nothing. Opening the store is the ordinary writer open, for the SDK and the CLI
alike (`adjudicate-interrupted` included): it applies its existing startup
repairs, such as settling a stranded run's submission or linking legacy
retries, before any operation runs, so a CLI refusal can follow those repair
writes. Use the read-only viewer to look without them. Retry keeps its
ANY-receipt fence, so a migrated call never gets a new attempt from it.

## Reading an original witness export (DE13f1)

The verifier reads a regular local UTF-8 file of at most 65,536 bytes.
It accepts one JSON object with exactly `version` (integer 1), `record` and
`digest`. Every object has unique member names. The digest is the existing
adjudication fingerprint of the original record, including its source, ID,
terminal state and entire attempt. Preserve the member order used to compute
it. The operator attests the record's provenance and its unique association
with the original operation. A matching digest checks the export's contents.
Copies indistinguishable to the issuing authority stay held.

Each original record carries `source`, a nonempty immutable record `id`,
`state` and an `attempt` object. The examples below assume the full matching
attempt. Extra fields refuse, including a proposed tool result.

| Source | Accepted original record | Example that stays held |
| --- | --- | --- |
| Admission journal (`journal`) | Journal record `reject-4` ends in `rejected_before_dispatch`. This authority closed the call before the execution epoch. A null key is allowed. The decision is `not_applied`. | `queued`, an outstanding writer, or a retained execution epoch contradicting the rejection. |
| Effect ledger (`effect`) | Transaction `txn-17` is `committed`. The decision is `applied`. A keyed `closed_unapplied` record yields `not_applied` when it also carries `all_effects: true` and `writers_closed: true`. Those fields belong only to this final negative state. | `reserved`, no transaction row, or a negative with `writers_closed: false`. None establishes a final barrier. |

The required `attempt` fields are recorded at the operation boundary.

| Original fields | Independent product authority |
| --- | --- |
| `store`, `workspace` | Exact path strings from the bound product header. |
| `root`, `initial_entry`, `initial_digest`, `request_id` | The run's root generation and committed seed entry ID, the adjudication fingerprint of that full entry, and the original submission request ID (JSON null if absent). The pre-submission format uses its validated header root and seed. |
| `conversation`, `parent`, `task`, `assistant` | The selected conversation, owning generation, leaf tool and saved assistant entry IDs. All IDs, including the root and seed entry, are positive safe JSON integers. |
| `call_id`, `tool`, `key` | The original provider call ID and offered name, and the child's own memo key or JSON null. A keyed record needs an independent matching memo. A keyless record needs the full original binding. |

For example, consider conversation 1 in an older store. Its admission journal
stored the full tuple below. Here `seed_digest` is the fingerprint of the
committed initial entry captured by the source at the time.

```python
attempt = {
    "store": "/work/run.sqlite", "workspace": "/work", "root": 2,
    "initial_entry": 1, "initial_digest": seed_digest, "request_id": None,
    "conversation": 1, "parent": 2, "task": 8, "assistant": 7,
    "call_id": "call:0", "tool": "append", "key": None,
}
record = {"source": "journal", "id": "reject-4",
          "state": "rejected_before_dispatch", "attempt": attempt}
export = {"version": 1, "record": record, "digest": fingerprint(record)}
```

With a matching product this yields `not_applied`. Changing the source state
to `queued` refuses even with its correct digest. For a different, keyed
operation, a ledger row with the matching original tuple,
`{"source": "effect", "id": "txn-17", "state": "committed", "attempt": attempt}`,
yields `applied`. The same tuple in a `reserved` row refuses. A committed
effect establishes only that recorded effect. Its original return value is
still unavailable.

The private reader checks the graph and receipt class again on the Session
line. A nonempty or unknown receipt keeps its existing disposition. The
SDK accepts the export as a local path (a string or `Path`). The CLI takes
the same file with `--witness` on `verify-blocked`. Use the profile recorded
for the store.

```bash
pipy durable verify-blocked --store ./run.sqlite --workspace . \
  --provider openai-codex --model gpt-6.2-sol --task 8 \
  --nonce 0123456789abcdef0123456789abcdef --witness ./original-record.json
```

The operation reads the file once and holds its detached record while checking
the store. A matching journal rejection acknowledges
`{"task_id": 8, "decision": "not_applied"}` in the SDK. CLI JSON adds its usual
operation and format fields. Initial validation returns the fixed refusal for
an unreadable, malformed or incorrectly bound export. After that validation
succeeds, a changed capture or a failed attempt to bind the same detached
record again on the committing line refuses `stale`. The source path and
record ID stay out of public output.

Repeat the nonce with the same task and export to recover a lost ACK. A
different path containing the identical export works. Omitting the export,
changing its identity, or naming another task with that nonce is a `conflict`.
A damaged stored proposal refuses `incompatible`. A fresh nonce cannot
decide the task twice. Replay checks the actual settle
checkpoint or the linked result entry. A terminal abort or fault permits
a decision-only ACK. An exact validation reblock also requires its nonce memo,
original receipt absence or empty incarnation, and retained fields that still
reproduce the frozen failure. Retry stays fenced if the child reblocks.

## Settling a verified failure (DE13f2)

The private verifier can stage a decision for an intent-less leaf after binding
the original witness. That commit marks the header, saves the private decision
and places the same child at `settle`. It freezes the bound output, details and
diagnostics and preserves receipt absence or the existing empty incarnation.
Settlement checks the private decision, call, leaf, round and receipt again. Its
single commit appends a `pi.tool-result` entry and ends the child as failed,
with one model entry reference. If the parent aborts after verification, its
round closes with this same correlated result for the child.

| Verified fact | Fixed child error and model explanation |
| --- | --- |
| `not_applied` | The operation was not applied. |
| `applied` | An effect was recorded. The original tool result is unavailable. |

The closed entry carrier is `data.nativeVerifiedFailure`, version 1. Its
projection uses the original tool name and provider call ID. When retained
output or diagnostics exist, the model gets that output and a harness trailer
with the diagnostics and fixed explanation. Retained details stay on the
completed message. The entry carries no controls, invocation key, timestamps,
duration or attempt counts. The provider can continue from this error once the
round closes. Inspection, CLI output and fork history use the same validated
result and terminal link. The scheduler never consults the external journal or
ledger. A damaged checkpoint, entry or child link cannot authorize a new call.

## Repair paths and the permanent hold (DE13h)

Ordinary resume never decides a historical blocked call. It returns `held`
(or, under a changed catalog, refuses `incompatible`) and writes nothing, as
often as it runs. Passive inspection names the task. Classify it with the
table above, then take exactly one of these paths:

| Stored evidence | Operator action | What resume then does |
| --- | --- | --- |
| Supported receipt (`receipt`, or a null-intent receipt bound by the memo key) | `verify_blocked(task_id, nonce=...)`, no witness | Settles the stored receipt unchanged. This preserves the first winner; it repairs nothing. |
| Absent or `{}` receipt, intact prepared intent (`interrupted`) | Repair path 1: `adjudicate_interrupted(task_id, nonce=...)` | Settles one correlated interrupted error. The original call never runs again. (In the acceptance stores it had run zero times or once.) |
| Absent or `{}` receipt, intent-less frame (`witness`) | Repair path 2: `verify_blocked(task_id, nonce=..., witness=export)` with the original journal or effect-ledger record | Settles one correlated failure: "The operation was not applied." or "An effect was recorded. The original tool result is unavailable." The original call never runs. |
| A decision already committed (`decided`), even if settlement reblocked | Replay the winning operation with its original nonce; it acknowledges and never decides again | Follows that decision's own recovery. |
| Another recovery route (`route`: a running execute, a settle) | None; C1 or settlement owns it | Recovers it normally. |
| Anything else | None. The call is held permanently. | Holds again. |

In both repair paths the next provider request carries the result once, in
the closed round, beside the other results of that round. Then the run
continues normally. Calls of the round that never ran still run once. A
repeated resume, a reopen or the same nonce again adds no entry, invocation
or provider request.

A permanent hold is a supported outcome, not a failure to repair:

- a receipt that is opaque, newer, malformed, mismatched or competing
  (`receipt_held_needs_repair`), whatever an operator asserts;
- a `witness` call without an original export, or with one that does not bind
  the exact attempt (another call ID, store, root, seed, key or state);
- a store whose saved catalog no current registry reproduces. The actual B
  sequential pre-intent call is one: B saved its sequential tool as
  unsupported, so every current catalog differs and its unstarted sibling
  would start. Verification, adjudication and resume refuse `incompatible`,
  even with the original journal;
- a broken or ambiguous graph.

A missing, revised or added tool cannot run a historical round either.
While any call of the round is still to start, or a result of the round
(recorded or in a stored receipt) asks to `terminate`, resume refuses
`incompatible` until the saved catalog is restored. Otherwise the round can
continue under the changed catalog only where the noninvoking recovery
rules above admit it, as a verified settlement does. A tool added later
never enters the saved offer. Held calls never block or
change unrelated healthy runs. An explicitly authorized DE10 retry stays a
separate decision that starts a new attempt and can repeat an effect;
neither repair path calls it.

The [acceptance tests](../tests/durable/test_de13_acceptance.py) take actual
DE12 and B stores (cut before invocation and after the append) through repair
path 1, and current-producer stores with their original journal and
effect-ledger exports through repair path 2, by the CLI on SQLite and the
SDK on Memory. Actual B stores supply the permanent holds. They compare every record, revision and counter and the
independent prepare, invocation, application and provider ledgers.

## Scope and remaining work

C1 landed at `5897353`; this bounded C2 operation landed at `06823ad`; DE13d's
classifier, DE13e's receipt migration, DE13f's witness settlement, DE13g's public admission and replay
and DE13h's end-to-end acceptance followed.
Unsupported intent-less/opaque historical authority stays held; only a future
decoder for an identified producer could move it to a supported class. The [restart limits](durable-restart-parking.md) are a separate increment; broader DE14
policy, P15/P16, nested DE24, ownership/retention and whole DE13/P21 parity
remain open. The
[implementation contract](specs/2026-10-27-de13c2-explicit-historical-adjudication-plan.md)
pins actual historical producers, transaction races and replay witnesses; a
contract alone is not runtime or review acceptance.
