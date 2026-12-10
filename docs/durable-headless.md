# Opt-in durable headless CLI (DE12)

## Start, resume and inspect

`pipy durable` is an explicitly reserved command family. It selects the native
durable SDK before legacy argument parsing, signal handling, settings, resources
or JSONL session resolution. Existing interactive, JSON, RPC and synchronous SDK
defaults stay unchanged until DE44. No CLI/TypeScript wrapper executes a product
request; one native SQLite PathOwner, Session and scheduler remain authoritative.

```bash
pipy durable start --store ./run.sqlite --workspace . \
  --provider openai-codex --model gpt-6.1-sol --thinking low --no-tools \
  --prompt 'Explain this isolated example' --format json
pipy durable resume --store ./run.sqlite --workspace . --format json
pipy durable inspect --store ./run.sqlite --format json
pipy durable inspect --store ./run.sqlite --task 5 --format json
```

`pipy durable tui` drives the same kind of store from the terminal UI; see
[the opt-in durable TUI](durable-tui.md). `pipy durable rpc` serves it over
the ordinary RPC framing; see [durable JSON/RPC](durable-rpc.md).
`pipy durable migrate stage|validate|activate|reverse` moves a native JSONL
session into a store and back; see
[migrating a native session](durable-legacy-migration.md#command).

Store paths are explicit. Start creates a new store; resume and inspect open
exact existing paths and never create/import/fall back to a JSONL file. The
workspace is explicit for execution, and the SDK validates its captured binding.
Inspect is passive allowlisted metadata, with optional numeric `--task` or
`--conversation`. It never constructs a catalog, reads credentials/material,
initializes/migrates task code, refreshes auth or enables execution. Terminal
resume without a profile reuses committed output without handlers or credentials.

For active resume, supply the same argument family as start: `--provider`,
`--model`, optional `--thinking` and `--no-tools`. Authentication uses the normal
existing environment/AuthStore authority. This command family has no credential
flags; unsupported/invalid values receive a fixed error without token echoes.
Unsupported Milestone A compaction, tree/fork/reset, queued input, extension commands and hooks,
RPC/streaming and full controls refuse before store creation/admission/effects.
There is no implicit second input or new runtime host.

An explicit profile also reads `images.blockImages` from the workspace's
settings once per provider request, as the ordinary loop does: global
settings, plus the project's `.pipy/settings.json` when the saved project
trust or `defaultProjectTrust` admits it (nothing asks, so an undecided
project stays untrusted). See [images in requests](durable-generation.md#images-in-requests).

Extension and MCP tools (DE24e2c): a profiled `start` or `resume` (and
`tui`, `rpc`) activates the workspace's extensions and starts its MCP
servers as an ordinary session loads them (the same settings and project
trust; MCP only while the `mcp` built-in extension is on and no extension
replaced `/mcp`), waits for the servers as an ordinary session's first
prompt does, and binds their tools in the store's tool catalog as registry
tools ([product catalogs](durable-tools.md#host-wiring-de24e2c)). Only the
extensions' tools take part; their commands, hooks, providers and UI do not.
`--no-tools` and a resume without a profile load neither. The servers stop
and the extensions are disposed when the command ends.

Start accepts exactly one `--prompt` or `--stdin`. Stdin supports a UTF-8 pipe,
FIFO or bounded regular file, preserves CRLF/content bytes after decoding, and
requires nonempty input within the normal user-message bound. A TTY or other
unsupported descriptor refuses before opening a store; `--prompt` works from a
normal TTY. EOF with empty input is an error. A crash after empty identity
creation but before atomic input admission leaves a real empty store: resume
returns fixed `no_input`, never success. Recover explicitly through the public
SDK `open_durable_product_session` → guarded `submit` → `resume`, or start at a
different new path. Do not delete/overwrite the old store or infer accepted input
from an empty identity.

## Recovery and explicit authorization

### Try a crash after one tool effect

From the checkout root, run the CLI process test with a fresh directory for
its SQLite files and JSON evidence. It uses a fake provider and sends SIGKILL
after the first tool has applied its effect and before the CLI saves its receipt.

```bash
proof=$(mktemp -d)
PYTEST_ADDOPTS="--basetemp=$proof/run" uv run pytest tests/durable/test_cli_process.py -k effect
uv run python - "$proof/run" <<'PY'
import json
import sqlite3
import sys
from pathlib import Path

path = next(Path(sys.argv[1]).glob("*/cli-kill-proof.json"))
proof = json.loads(path.read_text())
key = proof["interrupted_recovery"]["authority"]["intent"]["key"]
first = proof["result"]["counts"]
with sqlite3.connect(path.with_name("effects.sqlite")) as db:
    effects, = db.execute("SELECT count(*) FROM calls WHERE key = ?", (key,)).fetchone()
    after = {t: db.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
             for t in ("calls", "applications", "prepares", "providers")}
print("Interrupted tool invocations:", effects)
print("Active resume:", first)
print("Completed reopen:", after)
assert effects == 1 and after == first
PY
```

Expect one passing test. The interrupted tool (`keyed`) and the subsequent tool
(`later`) each ran once. The script counts the interrupted tool's invocations
by its call key, so a repeated invocation after resume would show 2. The two
totals show two calls, two applications, two prepares and two provider requests
both after active resume and after reopening the completed run without a
profile.

For your own interrupted run, inspect the store first. Then pass the original
store, workspace and execution profile to active resume. For example, to recover
the run from the start command above, from the same directory:

```bash
pipy durable inspect --store ./run.sqlite --format json
pipy durable resume --store ./run.sqlite --workspace . \
  --provider openai-codex --model gpt-6.1-sol --thinking low --no-tools --format json
```

Use the controlled test for the exercise. Killing a live provider request
before its receipt is stored can incur another charge on resume.

### Recovery authority

Current profile authority applies before first prepare. Once prepare commits,
the existing private request envelope pins provider/API/model, target, thinking,
options, pricing, cache/session and cutoff facts. Credentials remain live through
their normal authority. Prepared target/default drift refuses before transport;
terminal receipt reuse performs no old request/preparation and never reprices
saved usage. A pre-provider-receipt crash can reissue a possibly paid request:
one committed task/usage settlement does not prove one HTTP/paid attempt.

Intact recovered unsafe executes use the SDK's C1 uncertain interrupted result
without invoking the tool again. `resume --no-tools` can use this exception only
when all unresolved work has closed noninvoking authority; it does not authorize
pre-intent or old-request dispatch. Historical blocked intent/effect uncertainty
stays held on automatic resume even if no effect is observed. An operator can explicitly authorize a
distinct new attempt under the unchanged retry guards:

```bash
pipy durable authorize-retry --store ./run.sqlite --workspace . \
  --provider openai-codex --model gpt-6.1-sol --thinking low --no-tools \
  --task 8 --nonce 0123456789abcdef0123456789abcdef --format json
pipy durable resume --store ./run.sqlite --workspace . \
  --provider openai-codex --model gpt-6.1-sol --thinking low --no-tools \
  --task 9 --resolution-nonce 0123456789abcdef0123456789abcdef --format json
```

Use the returned numeric winner for resume; example IDs are illustrative.
Both nonce flags require exactly 32 lowercase hexadecimal characters, such as
`uuid.uuid4().hex`; reuse the same nonce for winner recovery.
Authorization alone does not execute. Same-nonce retry recovers its winner;
stale states, receipt-bearing blocked tasks and retained terminate controls do
not become safe replay. Old uncertainty stays private and is never forged into
old success. Nonfinal terminate can hold a waiting parent/later pending call;
final/only terminate can leave generation pending/blocked. Inspect derives the
retained-control reason. C1 does not migrate historical blocked states. The separate
[C2 adjudication command](durable-adjudication.md) can acknowledge an eligible
same-attempt decision without invoking it; it does not weaken retry guards.
`verify-blocked` (DE13e) migrates a held call's supported stored receipt to its
ordinary settlement, unchanged. For an intent-less call with an absent or
default-empty receipt, `verify-blocked --witness FILE` reads a local export
from the original admission journal or effect ledger. The public decision is
`not_applied` or `applied`. A lost reply can be recovered with the same
`--task`, `--nonce` and export, including after resume.

## Output, signals and physical lifetime

For start/resume, `--format text` prints the final completed assistant text;
`--format json` emits the completed envelope. Inspect, authorize-retry,
adjudicate-interrupted and verify-blocked always
emit their closed JSON report, including when `--format text` is supplied.
JSON run format version 3
emits `pipy-durable-output`: committed completed messages/rounds, saved usage
(the `pi.usage` ledger in Pi's spelling, `cacheRead`/`cacheWrite`/`totalTokens`;
version 2 carried the earlier `cache_read`/`cache_write`/`total_tokens`, P19u),
safe task outcomes and metadata. It preserves the current public DTO's complete
content blocks, IDs/correlation, optional zero/absence values, rich provider/tool
receipt payloads and structured-content absence versus null. Normal [tool details](tool-details.md) preserve scalar/array/null/absent values
with an explicit details_state, and optional finite nested evidence without
changing the original value. Historical canonical v1 unknown presence remains
unknown; this is DE13a normal-value support, not interrupted-error continuation.
Inspection adds allowlisted restart count and limit fields;
existing authorization reports are unchanged. Requests/settings/private auth
material/operator audit and arbitrary error strings never appear in output.
JSON emission adds no nesting cutoff to otherwise admitted OwnedJson values.
This full-content output is product data, not a metadata-only workflow event.
A run whose generation completed but whose input ended unanswered (a queued
reset after tools) exits 1 like a failed run, and `--format text` prints
nothing for it; the JSON envelope is unchanged and the input's settlement
shows the reason.

| Exit | Meaning after actual cleanup |
| --- | --- |
| 0 | Completed committed outcome whose run was answered, or acknowledged operator decision, successful output/flush and physical close |
| 1 | Failed/faulted/aborted outcome, a completed generation whose run ended unanswered (a queued reset after tools), or fixed runtime refusal |
| 2 | Invalid/unsupported command, signal domain or stdin descriptor |
| 3 | Durable held/uncertain work |
| 128 + signal | First handled TERM/HUP/INT (INT is130) |
| 141 | Broken output pipe |

The CLI supports main-thread default signal dispositions and preserves inherited
SIG_IGN, including nohup/background ignores. Custom callable handlers or off-main
invocation refuse before Runner/catalog/store work; embeddings use the async
SDK. Non-raising TERM/HUP/INT handlers retain the first exit disposition and
remain installed through real close/join and caller-loop cleanup. Exact prior
dispositions restore afterward. Repeated signals cannot inject SystemExit or
KeyboardInterrupt into cleanup. EOF/cancel/broken pipe/output backpressure and
loop teardown do not detach accepted acquisition, invocation or finalizers.
Noncooperation keeps close/path ownership pending; there is no timeout-success.
CLI code never changes inherited caller-controlled file-status flags. Readiness is advisory;
the existing owned-call seam retains actual read/write/flush work off the caller
loop. Cleanup stops further I/O admission and joins an accepted call/finalizer
before releasing the product/backend lease. A peer can invalidate readiness,
and a noncooperating syscall still keeps physical ownership pending.
Output flushes any existing caller-buffered prefix before writing the command
payload, then flushes again before reporting success.

Inspection is logically read-only under the existing same-owner lease/schema
policy: effective-WAL RO validation can create absent empty WAL/SHM or update
lock diagnostics; normal supported RW open/close can checkpoint sidecars. No
blanket byte-preservation or lock-bypass claim follows. Missing/pre-lock refusals
retain their no-creation contract. See [storage](session-storage.md) and
[inspection](durable-inspection.md).

## Restart limits

All five durable commands accept `--restart-limit`, defaulting to `5` for that
owner. Use exact `Infinity` for no limit. A finite JSON-number argument is
parsed as binary64 and floored when at least one; invalid numeric syntax and
overflow refuse. This intentionally rounds `9007199254740993` to
`9007199254740992`, whereas that nonexact raw Python integer defaults to five
through the SDK. Limits are not persisted or changed live.

There is no `retry-task` command and no parking. Release 1.5 removed both, and
bridge slice R15-2 removed them natively; see
[restart limits](durable-restart-parking.md). At the limit a tool call ends with
a `restart_limit` error result and the run continues, so `resume` reports the
run's outcome; a generation cut off in its prepare, request or tools phase ends
the run `failed` (exit 1). The JSON run output shows the tool's `recovery` cause
with reason `restart_limit`, and inspection no longer reports
`restart_parked`.

## Evidence and remaining scope

Native CLI tests use real subprocess SIGKILL at admission, provider in-flight/
response/receipt, assistant, tool intent/effect/receipt and final outcome. Actual
reopen counts distinguish requests, applications, prepares and usage. Fake
wires cover all supported construction families, SSE framing/terminal behavior,
credential rotation, drift and privacy; fresh-process openers test real held
invoke/finalizer/acquisition/output/cleanup ownership. A bounded synthetic live
Codex start plus resource-free terminal resume/inspect also ran; HTTP attempts,
paid count and unobserved provider session facts are not inferred from it. Full
supported live lifecycle acceptance remains with later product adoption.

The source-closed `headless-cli-v1` oracle uses genuine pinned public Harness
creation/submit/wait/reopen and COMMIT/SIGKILL/reopen request phases. Pi exposes
no durable CLI. The common profile compares only committed logical message,
tool order/effect counts, saved usage and unchanged terminal reuse. Exact raw
observations remain retained. With retries disabled, the prepared request cut ends
`interrupted` on both hosts before transport. The comparison reads the saved
model and cutoff and checks that no request carried an API or session.
The unprepared case resolves the current model and sends one request. Generated IDs normalize only by
actual within-side correlation. Schema-valid CLI0/1 controls and malformed CLI2
bodies remain distinct, and every pure API attester runs in its own fresh
process, imports explicit pure lazy roots, rejects loaded-unlisted/source drift
and never reruns effects. All mutant bodies live under `mutants/`; all process
receipts/streams under `processes/`; producer/recipe files remain immutable.

Original DE12/Milestone A acceptance and all43 whole OPEN parity rows remain.
DE14b–16 graph/version/cleanup, DE18/19 queues, DE20 context,
DE24/25/30 nested/extensions/full controls, DE26 streaming, DE27/28 history/
views and DE27/28/41 publication budgets, and DE41–44 broader adoption/defaults
retain their owners. Pi successor-generation versus native same-parent graph
and quadratic retained request history remain explicit DE15/28 and DE27/28 debt.
