# Opt-in durable JSON/RPC (DE43b)

`pipy durable rpc` serves the ordinary [RPC framing](rpc.md) over one durable
SQLite store. It is opt-in: `pipy repl --mode rpc` keeps the JSONL session
tree and its behaviour until the default switch (DE44).

```bash
pipy durable rpc --store ./run.sqlite --workspace . \
  --provider openai-codex --model gpt-6.1-sol
```

A missing store path creates a new store; an existing one is opened exactly,
as `pipy durable resume` opens it. `--provider` and `--model` are required;
`--thinking`, `--no-tools` and `--restart-limit` work as for `start`, and
the workspace's extension and MCP tools are bound as for `start`
([host wiring](durable-tools.md#host-wiring-de24e2c)). A store
that refuses to open (for example a second writer, or a missing profile)
ends the command with `Durable command unavailable: <code>` on stderr and
exit code 1 before any line is read; the code is `busy` while another
process owns the store as writer.

## Ordinary `--mode rpc` under the durable policy (DE44e)

`pipy --mode rpc` reads `PIPY_DURABLE_DEFAULT` once and resolves its
session flags (`-c`, `-r`, `--session`, `--session-id`, `--fork`,
`--no-session`, `--session-dir`) through the
[ordinary selector](durable-session-selection.md) before it builds a host.
When the selection is durable, the command is served by the same server as
`pipy durable rpc` (everything on this page applies, `durableKey` included);
otherwise the ordinary server runs unchanged:

| Selection | Server |
| --- | --- |
| A new session under `1` or with the variable unset (the default since DE44h; plain start, `-c`/`-r` with no session yet, a new `--session-id`) | A born-durable SQLite store `<timestamp>_<id>.sqlite` in the workspace's session bucket |
| `--no-session` under `1` or unset | Memory: no session file, `sessionFile` is `null` (the provider profile's auth store keeps its request material at the first request, `<auth_path>.request-material`, as for every durable session) |
| An existing durable store or a migrated session (`-c`, `-r`, ID, prefix or path), under either value | That store, opened with its selected binding |
| A JSONL tree, a new session under `0`, `--no-session` under `0` | The ordinary server |

```bash
pipy --mode rpc --native-provider openai-codex --native-model gpt-6.1-sol
# later, under every value: reopen the same store
pipy --mode rpc -c --native-provider openai-codex --native-model gpt-6.1-sol
# rollback: new sessions on the legacy server
PIPY_DURABLE_DEFAULT=0 pipy --mode rpc \
  --native-provider openai-codex --native-model gpt-6.1-sol
```

The server binds the seven built-in tools (DE44i) with the ordinary
loop's [tool stops](durable-tools.md#ordinary-tool-stops-de44i) stored in
the session (50 invocations per run, a failed run on the third malformed
call in a row); `--no-tools` binds none. Tool calls produce the
`tool_execution_*` events of `pipy durable rpc`. Since DE44l the server
also binds the activated extensions' and the configured MCP servers' tools
and honours `--tools`, `--exclude-tools`, `--no-builtin-tools`, `-e`/`-ne`,
`--no-mcp`, extension flags and the `defaultTools` setting
([the ordinary tool catalog](durable-tools.md#the-ordinary-tool-catalog-de44l)).
Another catalog on an existing store is taken from its next run on
(DE44p); since DE44q a session bound with extension or MCP tools forks
and clones with its prompt-section rows
([children](durable-session-selection.md)).

`get_state` and `get_session_stats` name the store as `sessionFile` and
its outer session ID as `sessionId`. An invalid `PIPY_DURABLE_DEFAULT`, a
selector refusal (`legacy_choice_required` when `-c` under the durable policy finds a
JSONL session latest: reopen it with `--session` or migrate it) and the
refusals below end the command before a line is read (`pipy: <reason>`,
exit code 2); a store that does not open answers as `pipy durable rpc`
(`Durable command unavailable: <code>`, exit code 1). A `--session` that
matches nothing keeps the ordinary behaviour.

What the durable route cannot bind yet is refused by name before any store
write, with the supported next action:

| Capability | Refused when |
| --- | --- |
| `tools` | a store created by `pipy durable` with tools (no ordinary stops) refuses `Durable command unavailable: tools`; another catalog on an ordinary store is taken at the next run boundary (DE44p) |
| `reaching_tools` | an extension tool that presents other tools (`prepare_loadout`) beside durable code mode and `tool_search` with tools to load together, or one that changes `codemode`'s declaration (presented as in the ordinary session otherwise, DE44zb, each round again beside `tool_search` and merged with code mode's presentation, DE44zj); one with `reaches_tools` runs since DE44y; code mode, `codemode.mode: "only"` included, is installed where the ordinary session registers it (DE38c1, DE44zb) |
| `extension_hooks` | an activated extension registers `before_agent_start` hooks beside listed MCP servers or with a model that takes mid-conversation system messages (`set_model` and `cycle_model` to such a model answer this refusal as their error and change nothing), or `mcp_servers_change` hooks beside the built-in MCP (every other event runs: [DE44v](durable-hooks.md#ordinary-extension-hooks-and-commands-de44v), [DE44z](durable-hooks.md#the-other-events-de44z), [DE44zc](durable-hooks.md#before_agent_start-and-mcp_servers_change-de44zc), [DE44ze](durable-hooks.md#provider-request-and-header-hooks-de44ze)) |
| `extension_providers` | an activated extension registers the provider of the startup model but does not list the model (the ordinary catalog has only the extension's models of that provider, DE44za); `set_model` to such a model answers `unknown provider/model` and `cycle_model` skips the provider. A model the extension lists runs on its provider at startup; `set_model` to a model of an extension's provider switches when the ordinary RPC lists it (DE44zh: available, a tool-capable port from its factory), else answers `unknown provider/model` ([extension providers](durable-hooks.md#extension-providers-de44zd)) |
| `provider` | neither `--native-provider`/`--native-model` nor the `defaultProvider`/`defaultModel` settings name a catalog model, or they name the fake provider |
| `thinking` | an invalid `--thinking` level |

Settings and resources (DE44m) resolve as in the ordinary `--mode rpc`:
the profile is the print route's (the CLI's provider and model, else the
settings' defaults, under the trust `--approve`/`--no-approve` and a
global extension's decision resolve), `--api-key` is the starting
model's runtime key (never stored; it also authenticates that provider's
models for `cycle_model`: the key belongs to the provider of the catalog
row startup resolves, and a model of another row's provider gets none),
`--models` scopes `cycle_model` (`isScoped`),
and the start's system prompt (prompt flags, context files, skills,
`--skill`) and `--tool-budget` are stored when the store opens, also when
continuing one, and in the replacement of `new_session`,
`switch_session`, `fork` and `clone`; a run seeded before keeps its
prompt. A migrated store stores the start with its first, seeding
admission (a `set_model` or `cycle_model` that changes the model before
it writes at once and takes the start with it); one whose imported history cannot be seeded stores none.

Ordinary RPC accepts `--fork` and `--name`. On an idle store, `clone`,
`fork` with an `entryId` from `get_fork_messages`, and `new_session`
move the connection to a fresh sibling file. `switch_session` takes an
exact `sessionPath`; the connection then runs on that session's model, and
a session whose model this start cannot run refuses `incompatible` and
names it. Read `get_state` for the active identity, file and
name. `set_session_name` accepts a nonempty `name`. A `durableKey` is unique
within one session: a completed transition writes no events for the target's
committed history (read it with `get_messages`), and every event after its
response belongs to the target, so a client starts a new key set at that
response. When closing the previous session fails, the transition has
still completed: the command succeeds and stderr gets one line.
[Supported history and targets](durable-session-selection.md#children-and-picker-edits-de44a2)

A `prompt`, `steer` or `follow_up` whose text is a `/name` a skill,
prompt template or custom command claims is admitted as its expansion, as
the ordinary RPC expands it. A `prompt` that names an activated
extension's command runs it at once and answers `{"disposition":
"handled"}` (a failed command writes Pi's `extension_error` line first);
`steer` and `follow_up` naming one answer `Extension command "/<name>"
cannot be queued. …`; `input` hooks see each text first and one that
handles it is answered `handled` (DE44v,
[ordinary extension hooks](durable-hooks.md#ordinary-extension-hooks-and-commands-de44v)).
`/mcp` runs as the ordinary RPC runs it (DE44zh,
[`/mcp`](durable-hooks.md#mcp-de44za)): on a thread, its notices as
`notify` `extension_ui_request` records, a choice among servers as a
`select` and a sign-in's redirect URL as an `input` the client answers with
`extension_ui_response`, then `{"disposition": "handled"}`; `steer` and
`follow_up` answer `Extension command "/mcp" cannot be queued. …`. A
changed server's tools are taken at the next idle admission. A form that
changes a server refuses while a run or compaction is live or queued in
the store (`A durable session changes MCP servers only when no run or
compaction is live or queued; …`; a failed run's kept inputs count), and
an input or a `compact` sent while such a form runs answers `An /mcp
command that changes MCP servers is running; …`. A prompt whose
string `id` is already committed is answered with its submission, as for
any other input (a known resend runs no hook or
command and reads no reference again). Other text is sent as the `input`
hooks leave it, its `@path` and `@image:` references resolved from that
text as in the ordinary RPC, a
skipped reference's line on stderr
([DE44t](durable-generation.md#input-references-de44t)); `@image:`
images follow the input's `images` under the same limits. The
request carries the ordinary system prompt with the bound tools
(workspace context files unless `--no-context-files`; the skills the read
tool can load unless `--no-skills`), as the
[ordinary SDK](sdk.md#ordinary-sdk-under-the-durable-policy-de44c) builds
it. Each durable report is one content-free `pipy: Durable report: …` line
on stderr; stdout carries the protocol only. Limits are listed in the
[DE44 work order](specs/2026-12-09-durable-de44-slices.md).

## Images (DE44n)

`prompt`, `steer` and `follow_up` take `images`, a list of Pi
`ImageContent` blocks (`{"type": "image", "data": <base64>, "mimeType"}`),
on `--mode rpc` under the durable policy and on `pipy durable rpc`. The
ordinary `@image:` limits apply before anything is admitted: at most 4
images, each at most 5 MiB and 16 MiB together once decoded, PNG, JPEG,
GIF or WebP whose magic bytes match `mimeType`. A violation answers
`images: oversized_image`, `images: attachment_budget_exhausted` or
`images: unsupported_or_non_image_type`, a value that is not such a list
`invalid_request`, unless the string `id` is already committed (that
resend is answered with its submission). An empty list is no image.

The user message stores the images after its text, as Pi does: events and
`get_messages` show `content: [{"type": "text", ...}, {"type": "image",
"data", "mimeType"}, ...]`, and a queued input keeps them in its inbox
item. The provider receives them as Pi sends them (DE44o): the message
carries its own images after its text in every request whose history
holds it (a tool round's, a later turn's, the next run's after a failed
or aborted one), on every provider wire (Anthropic and Bedrock, OpenAI
Responses, Google, Chat Completions). As in Pi there is no per-request
image budget; the limits above apply per input. A request is derived from
the stored context, so a recovered or retried request sends the same
images. With `images.blockImages` each such message carries the line
`Image reading is disabled.` instead, and a model whose catalog row has no
`image` input gets `(image omitted: model does not support images)`; the
stored message keeps its images. Inspection and report lines carry no
image data. A store holding such a message refuses reverse migration (the
native session file keeps the text only).

## Protocol

One JSON command per LF-delimited line on stdin; responses (with the
request `id` echoed) and agent events on stdout, as `--mode rpc`. One process
writes a store at a time: while `pipy durable rpc` serves it, every other
writer (the SDKs, the headless commands, the TUI) is refused by the store
lease. A client hands the store over by closing stdin (or by the process
dying); the next mode opens the same path.

| Command | Durable behaviour |
| --- | --- |
| `prompt` | Admits the message with the request `id` as its request ID, answers `{"disposition": "started"}` for a placed input or `{"disposition": "queued"}` for a receipt without a run, which is an input waiting for placement when first admitted. RPC drives the run; while a `compact` here drives runs from items a failed run kept, RPC starts no resume beside it: the compaction drives a prompt queued on its run, and the last pending `compact` here starts the resume for what remains. A `compact` sent while a run executed here drives nothing a later prompt starts, so that prompt resumes at once and its resume finishes the compaction; while such a `compact` drives what that run left (after it ended), it counts as an idle one. Resending a prompt with the same string `id` returns the same submission and runs nothing twice; the disposition then reflects the stored receipt, not its settlement, so a replay of an input that was withdrawn or settled `unanswered` before any boundary placed it still answers `queued` (one placed before its run failed keeps its run and answers `started`) (`pendingMessageCount` and the event stream show the committed state); a prompt without a string `id` is not deduplicated. `images` are admitted under the ordinary limits ([Images](#images-de44n)). |
| `bash`, `abort_bash` | As `--mode rpc` (DE43f): the command runs in the workspace through the same allowlisted command sandbox, with the same `bash_execution_update` deltas and the same response; `abort_bash` cancels running commands. Before answering, the execution is recorded as a `bashExecution` display-only entry through the host commit, so every mode that opens the store shows it; see below. |
| `get_state` | From the completed view: `messageCount` counts the listed messages (a migrated store's imported branch, DE44j, then committed entries and recorded bash executions), `pendingMessageCount` counts queued input submissions (including items a failed run kept), `isStreaming` is true while a run executes here (a resume RPC started, while it holds the product control and until it returns) and its written events have not ended it; it stays false for a run only a `compact` drives, also while a resume waits behind that compaction (the compaction's own state is `isCompacting`). `model`, `thinkingLevel`, `steeringMode`, `followUpMode` and `autoCompactionEnabled` are the effective configuration (DE43c5: the header's selection, the stored settings over the host's; `thinkingLevel` is `off` when neither sets one), `isCompacting` is true while the committed `pipy.live` lists a compaction (DE29h), `sessionId` is the store's conversation ID. |
| `get_messages` | The committed conversation entries (user, assistant, tool result) in the ordinary message shape, with each display-only bash execution (RPC `bash`, a terminal `!!` line) as a `bashExecution` message (`command`, `output`, `exitCode`, `cancelled`, `truncated`, as Pi lists its bash executions) and each terminal `!` line (DE44zl) as a `user` message holding the ordinary `Ran …` text, at its committed place. A migrated store's imported branch (DE44j) comes first, its system messages included, as the ordinary `get_messages` lists a tree; `get_state.messageCount` and `get_last_assistant_text` count it, `get_session_stats` does not. [Imported history](durable-legacy-migration.md#imported-history-on-every-view) |
| `get_last_assistant_text` | The last committed assistant text; without one, the last assistant text of a migrated store's imported branch (DE44j); else `null`. |
| `get_session_stats` | Message counts from the committed entries (`totalMessages` includes recorded bash executions, `userMessages` a terminal `!` line, DE44zl); tokens and cost from the committed usage settlements. |
| `get_commands` | An activated extension's commands as `--mode rpc` lists them (`source: "extension"`, DE44v) on an ordinary route; prompt templates and skills are not listed yet, and the explicit `pipy durable rpc` lists none. |
| `get_available_models` | Ordinary route only (DE44zh; `pipy durable rpc` answers `unsupported`). `{"models": [{"provider", "id"}, …]}` in catalog order, as the ordinary RPC lists them: rows of configured auth whose ordinary construction builds a tool-capable port, an activated extension's provider in place of the built-in rows of its name, and the current model when it is no catalog row. |
| `get_tree`, `get_entries` | Ordinary route only (DE44q; `pipy durable rpc` answers `unsupported`). Pi's `{tree, leafId}` and `{entries, leafId}`: the records `get_messages` lists as one linear branch of `message` entries (`id`, `parentId`, `timestamp`, `message`), each node `{entry, children}`. An entry's `id` is the durable entry ID that holds the record (the ID `fork` takes; a later record of the same entry is `<id>:<n>`); a migrated store's imported branch is numbered `imported-<n>`. Durable entries record no wall-clock time, so `timestamp` is the Unix epoch. `get_entries` with `since` lists the entries committed after it, or answers `Entry not found: <since>`; `get_entries`' `leafId` is the newest committed entry (a tool result can commit after a shell record listed after it), `get_tree`'s the end of the listed branch. No labels. |
| `compact` | DE29h: the product's `compact(customInstructions)`, answered once the compaction is terminal with Pi's `CompactionResult` (`{"submissionId": …}`, or `{}` when there was nothing to compact); a compaction that did not complete answers the error `compaction <status> (<reason>)`, a product refusal its code. Other commands are served meanwhile. A `prompt` or further `compact` sent while it holds the idle conversation waits for it and answers when its turn comes, and every input sent after one that waits keeps its place behind it. A `steer` or `follow_up` with nothing waiting before it answers at once, `idle` when no run is active; `new_session`, `switch_session`, `fork` and `clone` refuse `busy` until then. EOF waits for it as for a run. `pipy --mode rpc` compacts under the `compaction.*` settings; the explicit `pipy durable rpc` opens the store without `settings`, so its policy is Pi's with `enabled: false`. |
| `steer`, `follow_up` | Queue a nonempty text `message` for the active run. The acknowledgement carries the submission ID. See busy controls below. |
| `abort` | DE43c4: the product's `abort()`. One commit marks the conversation's live work (the run's generation, its tool calls, a live compaction) and withdraws its queued inputs (`unanswered`/`aborted`); the run ends `aborted`. The response (`{"type":"response","command":"abort","success":true}`) follows once that work has physically retired and the events it committed (the run's `agent_end`) are written. Inputs still waiting for a `compact` are taken back before the mark: each answers the error `aborted` and never runs. With nothing live it only withdraws queued inputs (with none, it writes nothing) and succeeds. When marked work is left after the cleanup resume (it refused, such as `selection_required` for an authorized retry), the response is that refusal. See below. |
| `set_steering_mode`, `set_follow_up_mode`, `set_auto_compaction`, `set_auto_retry`, `set_thinking_level`, `cycle_thinking_level`, `set_model`, `cycle_model` | DE43c5: the product's `configure`, while a run executes and while idle (a model change only while nothing is live); see [configuration](#configuration-de43c5). |
| `abort_retry` | The durable product counterpart's refusal, `incompatible` (DE43c4), while a run executes and while idle. |
| everything else | The ordinary well-formed error response with `"error": "unsupported"`. |

Parse errors and unknown commands answer exactly as `--mode rpc` does. A
product refusal is the response's `error` string, using the same
`DurableProductError` code the SDKs raise. Private backend failures answer `unavailable`.

## Busy controls (DE43c)

Send `{"type":"steer","id":"hint-1","message":"Use the existing test fixture"}`
to place a steer after tools or at the final boundary. A `follow_up` waits
for the final boundary and starts or joins the successor run. Both commands
acknowledge the inbox commit with `{"disposition":"queued","submissionId":…}`.
A string `id` identifies an input across reconnects. Resending it
acknowledges the same submission even after placement. Each fresh key
requires an active run (`idle` otherwise). A legacy active run without
submission membership refuses `incompatible`. Empty text returns
`invalid_request` on all three durable interfaces. RPC `steer` and
`follow_up` take `images` as `prompt` does ([Images](#images-de44n)).

Both SDKs expose `steer(content, request_id=...)` and
`follow_up(content, request_id=...)`. The returned `DurableAdmission` names
the submission for `submission_status` and `wait_submission`. An admitted
run can receive these controls before `resume()`. The controls themselves
do not dispatch. A failed run applies its existing inbox policy.

A busy `prompt` queues a follow-up by default. Send
`{"type":"prompt","id":"p2","message":"Use the fixture","streamingBehavior":"steer"}`
to steer. Admission and the run's final boundary share one transaction line.
If the boundary ends the run first, RPC waits for its event drain and starts
the next run. A repeated string ID identifies the same submission across
`prompt`, `steer` and `follow_up`.

Both SDKs and `host_tx.submit` accept `when_busy="steer"`, `"followUp"`
(the default), or `"reject"` (raises `busy`). A queued receipt has a
submission ID and no entry or generation ID until placement. An idle SDK
admission still requires an explicit `resume()`.

`abort` (DE43c4) is Pi's `Conversation.abort` on the product conversation.
Its commit marks every live foreground task of the conversation and
withdraws the queued inputs; the generation's abort handler ends the run
`aborted` (a request in flight is cancelled, a tool round is closed with an
error result for each call: `aborted` for one that cannot have run,
`interrupted` for one that may have). While a run executes, its resume runs
the cleanup; when nothing executes the marked work any more (a run its
resume left), the abort starts a resume, which only runs the abort handlers;
work it did not mark (a background compaction) gets none. Commands are
handled in order, so a `prompt` sent after `abort` waits for its response
and then starts a run of its own. A process killed before the commit leaves
the run to finish on the next open; one killed after it leaves the run to end
`aborted` there without a provider request. `abort_retry` keeps refusing
`incompatible`: DE17 persists retry backoff and DE19c records operator
retries, but cancelling just the selected run's retry attempt still needs a
product operation (DE43c4 decision: refused in RPC and both SDKs).

## Configuration (DE43c5)

The configuration commands take the ordinary arguments and answer the
ordinary errors for a bad one (`invalid steering mode`, `invalid follow-up
mode`, `enabled must be a boolean`, `set_auto_retry requires an exact boolean
enabled`, `unknown thinking level: <level>`, `unknown provider/model`). Each
calls the product's `configure`: one commit to the store's settings
document, so a reopened RPC, SDK or TUI process keeps it. On the ordinary
route a session that `new_session`, `fork` or `clone` starts takes these
settings over from its source; `switch_session` uses the target's own.

| Command | Takes effect |
| --- | --- |
| `set_steering_mode`, `set_follow_up_mode` | At the next inbox boundary, also of the run executing now (the boundary reads the stored modes in its own commit). |
| `set_thinking_level` | At the next prepare: a request already prepared keeps its level. The response is followed by `thinking_level_changed` when the level changed. |
| `cycle_thinking_level` | Pi's cycle over the model's available levels; `data: null` for a model without reasoning, else `{"level": …}`. |
| `set_auto_compaction` | At the next prepare's threshold check, over a per-model `modelOverrides` `enabled` too (without it, `pipy --mode rpc` follows the `compaction.enabled` setting, and the explicit `pipy durable rpc` has none). |
| `set_auto_retry` | At the next failed provider attempt. |
| `set_model` | Builds the profile for `provider`/`modelId` from the catalog as the command line does and answers `{"provider", "id"}`; on the ordinary route a model of a provider an activated extension registers switches only when `get_available_models` lists that selection (DE44zh; a listed case variant switches to the row the ordinary construction finds), else answers `unknown provider/model` and keeps the model, also when an empty field would take the settings' default. The carried thinking level is clamped to the new model in the same commit, as Pi `setModel` re-applies it (`thinking_level_changed` follows when that changes it). Only while nothing is live: while a run or any task is live it answers `busy` and changes nothing. One commit rebinds the store's header selection; the runs before it keep theirs. |
| `cycle_model` | The next of the catalog's models with configured auth (catalog order; on the ordinary route the models `get_available_models` lists, DE44zh); `{"model", "thinkingLevel", "isScoped": false}`, `data: null` with fewer than two. `busy` as `set_model`. |

After a model change the store opens only with a profile for the new
model: start the next `pipy durable rpc`, `tui` or SDK session with that
`--provider`/`--model` (`get_state.model` names it). An ordinary start
(`pipy`, `-p`, `--mode rpc`) finds it itself. A retry of a run from
before the change refuses `incompatible` (its request names the old model).

## Events and sequence keys

Agent events come only from committed facts. The completed watch's
snapshots go through the committed event projection and the ordinary
automation event serializer, so `agent_start`, `turn_start`,
`message_start` / `message_end`, `tool_execution_start` /
`tool_execution_end`, `turn_end` and `agent_end` have the ordinary shape and
order. A prompt's response is written before the events of its committed
input. Differences from `--mode rpc`:

- no `message_update` (streamed partials wait for DE26);
- `tool_execution_update` comes from committed tool progress (DE43f2,
  below), so it shows what the call's progress commits held, not every
  chunk the tool wrote;
- nested calls (`parentToolCallId`) show only while their caller runs (as
  Pi's `pi.live.nestedTools`): a replay of a settled call writes none;
- no system message events: the system prompt is part of the stored
  request, not a committed conversation entry, so `get_messages` starts at
  the first user message.

Every event (except a progress update, below) carries one additive field, `durableKey`, the stable key of the
committed fact it projects: `entry:<entry id>` for a message (an input's
`agent_start`, `turn_start` and its message events share its key),
`round:<assistant entry id>` for a closed tool round's `turn_end`,
`outcome:<task id>` for a run's end and `attempt:<task id>` for the start of
an operator retry. A call its own tool task ran writes its
`tool_execution_start` under `tool:<task id>` and its `tool_execution_end`
under the result's `entry:<id>` (DE43f2). A fact's events are written
together, once per process.

Decision (DE43b): the key is an additive field on the ordinary events rather
than a separate record, so an ordinary client reads the stream unchanged and
a durable-aware client needs no correlation. A new process first writes the
events of every fact the store has committed, under the same keys, before it
reads a command; a reconnecting client skips the keys it already has. A
fact whose delivery a crash cut is written again on reconnect (at least
once).

A store whose committed history the event projection refuses (for example
a run started by a continue before any input) writes a notice on stderr,
writes no further events and, as the TUI, takes no `prompt`
(`unsupported`); the reads still answer. The refusal follows the events
written before the prompt's admission: a prompt admitted while a boundary
of the running run commits such a shape, before the events reach it, is
admitted and answered as usual (`queued` or `started`), and the stderr
notice marks where the events stop.

One such store the TUI continues: a fork (DE30f; `/fork` or `/clone`
in the TUI, DE42u1, or the SDKs) whose view inherits model messages from
its parent. The TUI draws those as restored history and takes prompts;
RPC writes the notice, no events and refuses `prompt` as above until
DE43 projects inherited history (`get_messages` already returns the
inherited messages). A
fork that inherits no model message (for example only a recorded `bash`
display) is projected as any store.

## Tool progress, nested and subagent calls (DE43f2)

While a tool round runs, every committed change of the round is written as
it commits (the completed watch also wakes on a call's progress commit):

- `tool_execution_start` once the call's task runs (`tool:<task id>`), so a
  call that runs for a while is visible before it ends; a replay writes it
  right before the end, under the same key;
- `tool_execution_update` whenever the call's committed progress changed:
  `partialResult` is `{content: [{type: "text", text: <retained output>}],
  details: <last details>}` (`details` absent when the call reported none).
  An update has no `durableKey`: it is the current committed progress, not a
  fact, and a new process writes the current progress once;
- a nested call (a call a running tool made) writes `tool_execution_start`
  (`nested:<task id>`), its updates and `tool_execution_end`
  (`nested-end:<task id>`) with `parentToolCallId`, while its caller runs.
  A call made with an explicit key (not a positive integer) writes no
  nested events; the SDK view still shows it.

The calls of a parallel round run side by side (DE25e), but the stream keeps
call order: a later call's `tool_execution_start` and updates wait until
every earlier call of the round has written its `tool_execution_end`, so a
live stream matches a replay of the same facts. A later call that runs a
nested call shows with that nested call's start, because nested calls end
with their caller and a replay has none. Once a call has shown its start, its
updates follow without waiting. Pi writes every start as its task runs; this
ordering is a declared difference (DE25e, P22).

A subagent call (the opt-in `subagent` extension, DE31e) is a call like any
other: its update's `details` name the child conversation
(`{"conversationId": <id>}`) while the child answers, as Pi's example 21
shows it. The product does not install the extension yet.

The same running round is in the SDK view:
`completed().tools` (Pi `pi.live.tools`: per call of the open round
`call_id`, `name`, `status` `pending`/`running`/`sleeping`/`done`, `task_id`,
`entry_id` once done, and `progress` with `output`, `dropped_bytes`,
`dropped_lines`, `details` and `diagnostics`) and `completed().nested_tools`
(Pi `nestedTools`: `call_id`, `parent_call_id`, `parent_task_id`,
`task_id`, `arguments`, `progress`, and once done `summary` and the stored
`result`). Both are empty once the round closed.

## Bash executions (DE43f)

`bash` answers exactly as `--mode rpc` does, also while a run executes.
The durable mode adds a record: once the command ended (or was cancelled),
its fields are appended as a `bashExecution` entry in one host commit
(`commit(callback)`, DE43e), then the response is written. A record that
cannot commit answers the product's refusal code instead of the output.
The record is display-only, as Pi 1.5 allows a `kind`/`data` write at any
time, also before the first prompt:

- the model does not see it (Pi's coding agent sends a bash execution to
  the model as text; that needs a durable model-visible write that can
  queue on an active run like the busy text admission DE43c3 added, which
  model-visible writes do not have yet);
- `get_messages` lists it, the TUI draws it as a restored `!` command, and
  the SDKs and the viewer return it under `completed().displays`.

The ordinary durable terminal records its `!!` lines the same way, and
its `!` lines as a `pipy.bash-execution` entry whose model message the
context sends (DE44zl, [Shell lines](durable-tui.md#shell-lines-de44zl));
`get_messages` lists such an entry as the user message the ordinary
`get_messages` lists for a `!` line.

A record written before the first `prompt` makes the store unreadable for
an older pipy, whose product binding accepted no entry before the first
input.

A bash command is not durable work: a process killed while the command runs
leaves no record and nothing runs it again; killed after the record
committed, the record is there once. EOF and Ctrl+C wait for running
commands to record and answer before the store closes (Ctrl+C cancels them
first).

## Handover to the other modes (DE43g)

The same store also opens in `pipy durable tui` and the SDKs (async,
synchronous, read-only viewer), one writer at a time. A mode killed during a
tool call hands its run to whichever mode opens the store next: that mode
settles the cut call once as an uncertain error result and finishes the run
without repeating an effect, and every prompt, answer and recorded `bash`
execution shows once in every mode (process acceptance in both directions:
TUI → RPC → sync SDK → TUI and sync SDK → RPC → TUI → sync SDK).

## Read-only mode (DE43d2)

`pipy durable rpc --read-only --store PATH --workspace DIR` serves the same
framing from a store another process drives (the TUI, another
`pipy durable rpc`, an SDK or a headless command), through the
[read-only viewer](durable-viewer.md): no store lease, no profile, nothing
written, recovered, resumed or run.

- Startup writes the events of every committed fact under the writer's
  `durableKey`, then reads commands; a private thread polls the store every
  50 ms and writes the events of each later commit. The records equal what
  the writer mode writes, so a client can switch between the two and skip
  the keys it has.
- `get_state`, `get_messages`, `get_last_assistant_text`,
  `get_session_stats` and `get_commands` read one fresh committed view, and
  the events of anything it shows that was not written yet are written
  before the response. In `get_state`, `model` is the store's committed
  provider and model, `thinkingLevel` is `null` (the store does not record
  it), and `isStreaming` is true while the written events have started a
  run without ending it: the writer runs it, or a killed writer left it
  for the next writer to recover. A migrated store's imported branch leads
  `get_messages` as in the writer mode (DE44j).
- `prompt`, `bash`, `abort_bash`, `compact` and the busy controls and
  settings answer the error `read_only` before anything is read or run.
  Other commands answer `unsupported`; parse errors and unknown commands
  answer as `--mode rpc`.
- A missing store refuses `not_found`, a store this process writes or a
  non-store file refuses as the viewer does, with
  `Durable command unavailable: <code>` and exit code 1 before any line is
  read. EOF closes the viewer at once (exit code 0); Ctrl+C exits 130.

The viewer and a writer may run at the same time, in either order. When the
writer is killed, the viewer keeps answering from the store as it was left;
when the next writer recovers the run, the viewer writes the recovered
facts once (`tests/durable/test_durable_viewer_modes.py`).

## Reconnect, EOF and kills

Startup resumes an unfinished run once, as the TUI does: an unsafe tool call
cut by a kill settles as one uncertain error result under its original call,
and the run continues to its answer, without repeating a tool effect. A
held run is reported on stderr; its operator decisions stay
`pipy durable adjudicate-interrupted`, `pipy durable verify-blocked` and
`pipy durable authorize-retry`.

EOF on stdin waits for the run executing here, as `--mode rpc` drains its
active turn, at most 120 seconds; then the product session closes (which
joins the provider or tool call in flight and releases the store) and the
command exits 0. Ctrl+C, SIGTERM and SIGHUP close at once (exit codes 130, 143
and 129), also while EOF waits: the request or tool call in flight is
cancelled and no other starts. They cancel running `bash` commands and do not
wait for an extension command. Code of a tool or a hook that blocks delays
the end [only so long](durable-hooks.md#code-that-blocks-or-exits). A run cut by the bound or by a signal is not
marked aborted: like one cut by SIGKILL, it resumes on the next open. Send
`abort` first to end it for good.

The process test kills the RPC process with a provider call in flight and
after an unsafe tool's effect, starts a new `pipy durable rpc` on the store
and checks one result, one `agent_end`, unchanged effect counts and that the
replayed events equal what the killed process had written
(`tests/durable/test_durable_rpc.py`).
