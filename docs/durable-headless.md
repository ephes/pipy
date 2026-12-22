# Opt-in durable headless CLI (DE12)

## Start, resume and inspect

`pipy durable` is an explicitly reserved command family. It selects the native
durable SDK before legacy argument parsing, signal handling, settings, resources
or JSONL session resolution. Since DE44h the ordinary interactive, print, JSON,
RPC and SDK entry points create durable sessions by default as well
(`PIPY_DURABLE_DEFAULT` unset; `0` rolls new sessions back to the legacy
executor); see [below](#ordinary-print-and-json-under-the-durable-policy-de44d)
and [durable sessions by default](sessions.md#durable-sessions-by-default). No CLI/TypeScript wrapper executes a product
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

## Ordinary print and JSON under the durable policy (DE44d)

The ordinary headless modes (`pipy -p`/`--print`, a prompt on stdin, and
`--mode json`) read `PIPY_DURABLE_DEFAULT` once and select their session
with the [ordinary selector](durable-session-selection.md) before any
executor or session file exists. A value other than `0` or `1` refuses
before any file is opened.

| Selection | Runs on |
| --- | --- |
| New session (plain start, `-c`/`-r` with nothing to continue, a new `--session-id`) under `1` or with the variable unset (the default since DE44h) | A new born-durable SQLite store in the workspace bucket (`<timestamp>_<id>.sqlite`) |
| `--no-session` under `1` or unset | Memory: no session file |
| An existing durable store (`-c`, non-interactive `-r`, `--session` ID, prefix or path, `--session-id`) under either value | That store, durably |
| A legacy JSONL tree chosen deliberately, any new session under `0` | The ordinary executor, unchanged |

```bash
pipy -p --native-provider openai-codex --native-model gpt-6.1-sol 'Summarise the README'
printf 'Line one\nLine two\n' | pipy -p -c \
  --native-provider openai-codex --native-model gpt-6.1-sol
pipy --mode json -c \
  --native-provider openai-codex --native-model gpt-6.1-sol 'And now in one sentence'
```

Under the rollback `PIPY_DURABLE_DEFAULT=0` a new print or JSON session is a
JSONL tree on the ordinary executor, while `-c` or `--session <id>` still
reopens an existing store durably:

```bash
PIPY_DURABLE_DEFAULT=0 pipy -p --native-provider openai-codex \
  --native-model gpt-6.1-sol 'A legacy session'
PIPY_DURABLE_DEFAULT=0 pipy -p --session "$STORE_ID" --native-provider openai-codex \
  --native-model gpt-6.1-sol 'Continue the store'
```

The run binds the seven built-in tools (DE44i), as ordinary print does,
with the ordinary loop's stops stored in the session: 50 tool invocations
per run (a call past it gets `tool budget exhausted (limit 50)`) and a run
that fails on the third malformed call in a row (`DurableRunFailed`,
reason `tool_malformed`); see
[ordinary tool stops](durable-tools.md#ordinary-tool-stops-de44i).
`--no-tools` binds none. Since DE44l the run also binds the activated
extensions' and the configured MCP servers' tools and honours `--tools`,
`--exclude-tools`, `--no-builtin-tools`, `-e`/`-ne`, `--no-mcp`,
extension flags and the `defaultTools` setting, as ordinary print does
(see [the ordinary tool catalog](durable-tools.md#the-ordinary-tool-catalog-de44l)).
Continuing a store with another selection or other extensions or MCP
servers takes that catalog from the next run on (DE44p); a run a kill
left unfinished keeps the catalog it started with.

Under `1`, `-c` and non-interactive `-r` whose latest session is a legacy
tree stop with `legacy_choice_required`: reopen it with `--session` or
migrate it. The run binds the same product as the
[ordinary SDK](sdk.md#ordinary-sdk-under-the-durable-policy-de44c): one
input is admitted and driven until it settles (an earlier run a crash left
open settles first). Print writes the final answer to stdout; a run that
ends without an answer writes `pipy: run failed with DurableRunFailed: …`
(the fixed reason code only) to stderr and exits 1. JSON writes the
ordinary session header line (`id` is the outer session ID, `null` for a
path-bound store, a fresh one on Memory; `timestamp` is the run's start),
the committed events through the ordinary automation serializer, then one
`agent_settled`. Events are written once the submission settles, not while
it streams, and carry no streamed `message_update` deltas.

The request carries the system prompt the ordinary run builds with the
same tools (including the skills it lists when tools are bound): `--system-prompt`, `--append-system-prompt`, `SYSTEM.md`/
`APPEND_SYSTEM.md` and workspace instructions under the same project trust
(`--no-context-files` leaves the instructions out). The profile is the
CLI's `--native-provider`/`--native-model`, else the settings'
`defaultProvider`/`defaultModel`, with the ordinary startup thinking level
(`--thinking`, else `defaultThinkingLevel`, else `medium`, clamped to the
model) and the settings' retry and transport options (the resolved retry
policy also bounds the durable generation's retries: the same number of
attempts, base delay and cap as the ordinary run). An existing store
continues with its own provider and model, also when the settings' default
changed. A model named on the command line switches the session to it, as
`/model` does; while an unfinished run still needs the old model this refuses
and names that model. A session whose model is no longer available refuses
before admission, names the model and says how to continue with another one
(`--native-provider` and `--native-model`). A migrated session keeps the model
it was migrated with and refuses another one. RPC and the terminal start the
same way. The thinking level is the invocation's, as with an
ordinary `-c --thinking`. An
explicit `--input-runtime` is checked as at ordinary startup.

What the binding cannot keep refuses by name with status 2 before any
session write or provider call (`… is not supported by a durable ordinary
session yet; …`): `tools` (a store `pipy durable start` created with tools, which has no
ordinary tool stops), `reaching_tools` (an extension tool that presents
other tools, `prepare_loadout`, beside durable code mode and `tool_search`
with tools to load together, or one that changes `codemode`'s
declaration; it is presented as in the ordinary session otherwise since
DE44zb, each round again beside `tool_search` and merged with code mode's
presentation since DE44zj, and MCP resource tools, an extension tool with
`reaches_tools` and a deferred tool the selection names are bound since
DE44y; durable code mode, `codemode.mode: "only"` included, is installed
where the ordinary session registers code mode, see
[Durable tools](durable-tools.md#durable-code-mode-in-the-hosts-de38c1)),
`extension_hooks` (an activated extension that
registers `before_agent_start` hooks beside listed MCP servers or with a
model that takes mid-conversation system messages, or
`mcp_servers_change` hooks beside the built-in MCP; every other event runs
since DE44v, DE44z, DE44zc and DE44ze: [ordinary extension hooks](durable-hooks.md#ordinary-extension-hooks-and-commands-de44v),
[other events](durable-hooks.md#the-other-events-de44z), [DE44zc](durable-hooks.md#before_agent_start-and-mcp_servers_change-de44zc), [DE44ze](durable-hooks.md#provider-request-and-header-hooks-de44ze)),
`extension_providers` (an activated extension registers the model's
provider but does not list the model; a model it lists runs on the
extension's provider since DE44zd, [extension providers](durable-hooks.md#extension-providers-de44zd)),
or `provider` (no catalog model, or the fake provider); an activated
extension's command runs since DE44v, and a prompt that names `/mcp` runs
as the ordinary prompt mode runs it since DE44za (the status and the
usage; its notices have no UI and are dropped, no run follows; `login`,
`logout` and `reconnect` refuse `commands` before any store write). A prompt's `@path` and `@image:` references resolve as
in the ordinary run, from the text its `input` hooks leave, with its
skipped-reference lines on stderr
([DE44t](durable-generation.md#input-references-de44t)).

Settings and resources (DE44m) resolve as in the ordinary run. Each run
composes its start: the system prompt from `--system-prompt`,
`--append-system-prompt`, `--no-context-files`, `--no-skills`, `--skill`
and the settings and trust of that start, and the `--tool-budget`
(default 50). The start is stored when the store opens, also when
continuing one (Pi's `configure` with `instructions` and `maxTurns`); an
equal start writes nothing, and a run seeded before keeps the prompt it
was seeded with. A migrated store (DE41) stores the start with its first
admission, which seeds the imported history, so opening it with only a
start leaves it unwritten and reversible (a model or settings change
before that admission still writes at once, and a model change then
stores the pending start with it); one whose imported history cannot be
seeded stores none. A prompt `/name` that a skill, prompt template
(`--prompt-template`, discovered templates) or custom command claims is
expanded, and the expansion is the stored input, as in the ordinary run;
other text is sent as it is. `--api-key` is the starting model's runtime
key and is never stored; a generation prepared with it recovers only
when the recovering run passes a key again.

`--fork <ref>` starts a child and `--name` sets its display name.
On a terminal `-r` opens the [two-kind picker](durable-session-selection.md#children-and-picker-edits-de44a2).

JSON for a store whose history the event projection cannot show (a fork's
inherited history) refuses `json_events` with status 2 in the writer's
open instead: after the open-time repairs every writer open applies, which
may persist in the store, and before the activity marker, any admission or
provider call; print continues such a store. A committed view the store
cannot read stays `pipy: durable session unavailable: …` (status 1), and a
store another process owns as writer refuses `pipy: durable session
unavailable: busy` (status 1) before any admission. Under `0` and unset nothing changes for a
new session.

After a crash the session is continued like any other: the next `-c` run
settles the interrupted run once before its own input (in JSON its events
are written from its `agent_start`, before the new input's run; a stored provider
receipt is not requested again; a request cut off in flight is charged and
sent again under the [retry policy](durable-sleep-retry.md#generation-attempts)).
An answer committed before the output was written prints again without
credentials and without a provider call:

```bash
pipy durable resume --store <bucket>/<timestamp>_<id>.sqlite --workspace . --format text
```

Limits are listed in the [DE44d work order](specs/2026-12-09-durable-de44-slices.md).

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
