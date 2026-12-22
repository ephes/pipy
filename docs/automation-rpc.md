# Pi-Style Automation Modes: JSON Event Stream and RPC Protocol

Status: **shipped baseline; current Pi delta tracked**. The Pi-compatible
headless automation surfaces described here — `--mode json`, `--print`/`-p`,
and `--mode rpc` — are implemented and gated by
`scripts/parity_checks/automation_rpc_conformance.py --json` plus the focused
tests in `tests/test_native_automation_*.py`. This document is both the design
reference and the behavior contract; it is a pipy-owned Python design that reuses
the real native tool loop and session tree, not a TypeScript port. The original
specification was researched from the local Pi reference on 2026-06-02. Pi
`0.80.3` later added `get_entries` and `get_tree`, taking the command union to
31; both are now shipped in pipy's green 31-command baseline. Pi's later
`agent_settled` session event is now emitted on both the `--mode rpc` and
`--mode json` streams at the idle boundary (see below). The extension-surface
hook now ships independently without adding another protocol event.

Implementation map: `src/pipy_harness/native/automation/` (`jsonl.py` framing,
`agent_events.py` the canonical-event to Pi-dictionary projection,
`events.py` the projection sink protocol, `serialize.py` the canonical-message
to Pi-message representation, `run_modes.py` the
`--mode json`/`--print` one-shot drivers, `rpc.py` the long-lived RPC server);
the real `CodingSession.run` loop emits canonical events into this
projection via its fixed synchronous composite; the CLI wiring is `pipy repl
--mode json|rpc` / `--print` in `src/pipy_harness/cli.py`.

## Sources

Local reference checkout at `/Users/jochen/src/pi-mono`, especially:

- `packages/coding-agent/src/cli/args.ts` — `--mode text|json|rpc`, `--print/-p`
  parsing and help text.
- `packages/coding-agent/src/main.ts` — `resolveAppMode(...)` mode dispatch and
  `toPrintOutputMode(...)`.
- `packages/coding-agent/src/modes/print-mode.ts` — the `--mode json`
  full-event stream emitter and `-p` one-shot text path.
- `packages/coding-agent/docs/json.md` — documented JSON event-stream contract.
- `packages/coding-agent/src/modes/rpc/rpc-types.ts` — the authoritative RPC
  command, response, state, and extension-UI vocabulary.
- `packages/coding-agent/src/modes/rpc/rpc-mode.ts` — the RPC dispatch loop,
  async prompt handling, extension-UI bridge, shutdown, and backpressure.
- `packages/coding-agent/src/modes/rpc/jsonl.ts` — strict LF-only JSONL framing.
- `packages/coding-agent/src/modes/rpc/rpc-client.ts` — request/response
  correlation and the reference client API.
- `packages/coding-agent/src/core/agent-session.ts` — `AgentSessionEvent`
  union and `SessionStats`.
- `packages/agent/src/types.ts` — base `AgentEvent` union.
- `packages/ai/src/types.ts` — `AssistantMessageEvent` streaming-delta union.
- `packages/coding-agent/src/core/bash-executor.ts` — `BashResult`.
- `packages/coding-agent/src/core/compaction/compaction.ts` — `CompactionResult`.

Pipy current state:

- `docs/harness-spec.md` (`--stream`, CLI output convention, Deferred Work:
  "Network/wire-protocol RPC daemon"; the former `--native-output json` is
  removed).
- `docs/backlog.md` (Streaming Output Parity Track; "RPC and automation modes"
  in Current Largest Gaps item 5).
- `docs/session-tree.md` and `docs/extension-api.md` (house style; the native
  session tree and Python extension API this mode composes with).
- `src/pipy_harness/sdk.py` (product-session factories, types, and events).
- `src/pipy_harness/cli.py` (`pipy run`, `--mode {text,json,rpc}`, `--print`,
  `--stream`; `--native-output json` was removed and is now rejected with
  guidance).

## Target Outcome / Goal

Pipy should expose Pi-compatible headless automation surfaces through
pipy-owned Python boundaries:

- A Pi-style **`--mode json` full-event stream**: a one-shot run that emits the
  complete session event sequence (message content, tool calls/results,
  lifecycle, queue, compaction, retry) as LF-delimited JSON lines, exactly the
  surface Pi documents in `packages/coding-agent/docs/json.md`.
- A Pi-style **`--mode rpc` protocol**: a long-lived headless process that reads
  JSONL commands on stdin and emits JSONL responses and asynchronous session
  events on stdout, covering Pi's full command vocabulary (prompting, steering,
  follow-up, abort, model/thinking cycling, queue modes, compaction, retry,
  bash, session ops, fork/clone/switch, naming, message/command introspection)
  plus the extension-UI request/response channel.
- A **`--print/-p` one-shot** text mapping.

These are full-content automation surfaces. **The JSON/RPC event stream emits
full session events — assistant message content, tool-call arguments, tool
results, bash output — exactly like Pi.** The immutable native product session
tree is the separate full-content durable store. The "metadata-first privacy"
posture of the `pipy-session` workflow archive/catalog does **not** apply to
either full-content surface, and live JSON/RPC payloads never cross into that
metadata-only archive. Only auth secrets and credential tokens are never
emitted (standard). This is a deliberate, explicit divergence from the
archive's redaction rules, scoped to the automation transport.

Pipy's former `--native-output json` was a pipy-specific divergence that
emitted one final **metadata-only** object (counters, labels, record paths).
It was **not** a full-event stream and had no Pi equivalent. It has been
**removed**: the flag is now rejected with guidance pointing at the Pi-style
`--mode json` full-event stream described in this document.

This work composes with two existing target specs:

- `docs/session-tree.md`: the native session tree is the durable store that
  backs RPC session/fork/clone/switch/compaction/tree commands.
- `docs/extension-api.md`: the RPC extension-UI channel is the headless
  transport for the Python extension UI capability surface (`ctx.ui`).

The implementation may land in reviewed milestones, but the objective goal is
the full Pi-style automation vocabulary verified by the conformance gate below.

## (a) `--mode json`: Pi-Style Full-Event Stream

`pipy ... --mode json "<prompt>"` runs a single non-interactive session, sends
the prompt(s), streams every session event as one JSON object per LF-delimited
line to stdout, then exits. This mirrors `runPrintMode(..., { mode: "json" })`
in `packages/coding-agent/src/modes/print-mode.ts`.

### Stream framing

- Output is LF-only JSONL (`"\n"` separator, never `\r\n`). Payload strings may
  contain U+2028/U+2029; readers split on `\n` only. This matches
  `serializeJsonLine(...)` in `packages/coding-agent/src/modes/rpc/jsonl.ts`.
- The **first line** is the native session header (from the session tree store,
  see `docs/session-tree.md`):

  ```json
  {"type":"session","version":1,"id":"<uuid>","timestamp":"<iso>","cwd":"<abs path>"}
  ```

  Pi emits `getHeader()` first when present; pipy emits its native session
  header. The `version` field above is the **pipy native-session-tree format
  version** (`docs/session-tree.md`), **not** Pi's session version. Pi's current
  session format is **version 3** (`CURRENT_SESSION_VERSION = 3` in
  `session-manager.ts:28`; Pi v1 headers omit the field entirely). pipy does not
  copy Pi's version number; the two version namespaces are independent.
- Subsequent lines are session events emitted in occurrence order as the run
  proceeds.
- Diagnostics, warnings, and errors that are not session events go to **stderr**
  (matching pipy's existing CLI output convention and Pi's `console.error`
  usage). stdout carries only the header and event JSON lines.

### Event vocabulary pipy must emit

The event union is Pi's `AgentSessionEvent` =
`AgentEvent ∪ session-extension events`. Pipy must emit the full set with the
same `type` discriminators and semantically equivalent payload fields, sourced
from pipy's own native session/tool-loop event model (`coding/session.py`,
`ProviderPort`), not a literal TypeScript port.

Base agent-lifecycle events (Pi `AgentEvent`, `packages/agent/src/types.ts`):

| `type` | Payload fields | Meaning |
| --- | --- | --- |
| `agent_start` | (none) | One low-level agent run begins, including a retry continuation. |
| `agent_end` | `messages: Message[]`, `willRetry: boolean` | One low-level run ends. `messages` enumerates only that attempt run's canonical appends; the first includes its accepted user/system, retry continuations do not repeat them. pipy's session form adds `willRetry` (Pi's `AgentSessionEvent` overrides `agent_end` to add it). |
| `turn_start` | (none) | One model/tool-loop turn starts. |
| `turn_end` | `message: Message`, `toolResults: ToolResultMessage[]` | One turn ends (assistant message + any tool results). |
| `message_start` | `message: Message` | A system/user/assistant/tool-result message begins. |
| `message_update` | `message: Message`, `assistantMessageEvent: AssistantMessageEvent` | Streaming delta for an assistant message (assistant only). |
| `message_end` | `message: Message` | A message is finalized. |
| `tool_execution_start` | `toolCallId: string`, `toolName: string`, `args: object` | A tool call begins executing. |
| `tool_execution_update` | `toolCallId`, `toolName`, `args`, `partialResult` | A running tool reported a partial result. |
| `tool_execution_end` | `toolCallId`, `toolName`, `result`, `isError: boolean`, `durationMs?: number` | A tool call finished. `durationMs` is how long the tool itself ran, in whole milliseconds on a monotonic clock, without the `tool_call`/`tool_result` hooks; absent when the tool never started (unknown tool, invalid arguments, a call a hook blocked or one cancelled before it ran). |

A call that another tool made (a codemode script, or an extension tool's
`ctx.execute_tool`) has the id `<calling id>/<n>`, and its
`tool_execution_start`, `tool_execution_update` and `tool_execution_end`
carry the id of the calling call as `parentToolCallId`, as in Pi.

`result` and `partialResult` are Pi's `AgentToolResult` objects
(`docs/json.md` in Pi):

- `result` has `content`, the blocks of a `toolResult` message (see below),
  `details` when the result has them (the `nestedCalls` record of a tool
  that ran other tools among them), `structuredContent` when the tool gave
  machine-readable output (a durable session leaves out more than 50 KB of
  it, for example of a long `bash` output), `usage` (Pi's `Usage`) when the tool reported
  the spend of its own execution, and `terminate: true` when the result
  asks the agent to stop after the batch (an extension tool's
  [`terminate`](extension-api.md#ending-the-batch)).
- `partialResult` has `content` with one text block and, when the tool gave
  them, `details`. An MCP tool's progress is a partial result with
  `details: {server, tool}` that replaces the previous one, as is an
  extension tool's [`ctx.on_update`](extension-api.md#partial-results). `bash` streams
  its output as Pi's does: each update's text is the output so far, the
  last 2000 lines or 50 KB, and its `details` are `{}` until the output is
  cut, then `truncation` and the `fullOutputPath` of the file with all of
  it.

```json
{"type":"tool_execution_update","toolCallId":"call_1","toolName":"mcp__docs__search","args":{"q":"radius"},"partialResult":{"content":[{"type":"text","text":"Progress 1/2"}],"details":{"server":"docs","tool":"search"}}}
{"type":"tool_execution_end","toolCallId":"call_1","toolName":"mcp__docs__search","result":{"content":[{"type":"text","text":"found"}],"details":{"server":"docs","tool":"search"}},"isError":false,"durationMs":12}
```

Session-extension events (Pi `AgentSessionEvent`,
`packages/coding-agent/src/core/agent-session.ts`):

| `type` | Payload fields | Meaning |
| --- | --- | --- |
| `queue_update` | `steering: string[]`, `followUp: string[]` | Full pending steering and follow-up queues whenever they change. |
| `compaction_start` | `reason: "manual" \| "threshold" \| "overflow"` | Compaction begins. |
| `compaction_end` | `reason`, `result: CompactionResult \| undefined`, `aborted: boolean`, `willRetry: boolean`, `errorMessage?: string` | Compaction settled. |
| `session_info_changed` | `name: string \| undefined` | Session display name set/cleared. |
| `thinking_level_changed` | `level: ThinkingLevel` | Thinking/reasoning level changed (where the provider supports it). |
| `auto_retry_start` | `attempt: number`, `maxAttempts: number`, `delayMs: number`, `errorMessage: string` | Auto-retry attempt scheduled (one per retry, before the backoff). |
| `auto_retry_end` | `success: boolean`, `attempt: number`, `finalError?: string` | Retry sequence settled, once: success, a non-retryable or final failure, or `finalError: "Retry cancelled"`. |
| `agent_settled` | (none) | The agent run has settled into idle. Emitted on **both `--mode rpc` and `--mode json`** after the run's final `agent_end` (see below); the independently shipped extension hook does not duplicate this protocol event. |

`assistantMessageEvent` sub-union (Pi `AssistantMessageEvent`,
`packages/ai/src/types.ts`) carried inside `message_update`. Pipy must emit the
delta kinds it supports; the full Pi vocabulary is: `start`, `text_start`,
`text_delta` (`delta: string`), `text_end` (`content: string`),
`thinking_start`, `thinking_delta`, `thinking_end`, `toolcall_start`,
`toolcall_delta`, `toolcall_end` (`toolCall`), `done`
(`reason: "stop" | "length" | "toolUse"`, `message`), `error`
(`reason: "aborted" | "error"`, `error`). Each carries a `contentIndex` and the
in-progress `partial` assistant message where Pi does. Pipy streams `text_delta`
first (its provider streaming path already iterates text deltas); thinking and
tool-call deltas are emitted where the pipy provider/tool-loop produces them and
are otherwise omitted, never faked.

Message content shapes (carried inside the `message`/`messages`/`toolResults`
fields) follow Pi's `SystemMessage` (see [System messages](#system-messages)),
`UserMessage`, `AssistantMessage`, `ToolResultMessage`, and
the coding-agent extended messages `BashExecutionMessage`, `CustomMessage`,
`BranchSummaryMessage`, `CompactionSummaryMessage`. Pipy reuses its native
message/tool dataclasses serialized to the same role/content discriminators;
exact byte-for-byte field matching with Pi is not the gate (see Verification).

A `toolResult` message's `content` is one text block, or, when the result has
an image, Pi's ordered blocks: `{"type":"text","text"}` and
`{"type":"image","data","mimeType"}` with base64 data. The `result` of
`tool_execution_end` has the same `content`. Both carry `usage`, Pi's
`Usage` object, only when the tool reported the spend of its own
execution; an absent `usage` means none was reported.

The `toolResult` message of a tool that ran other tools (a `codemode`
script, or an extension tool through `ctx.execute_tool`) carries the
bounded record of those calls as its `nestedCalls` field, in `turn_end`,
`agent_end` and `get_messages`, as Pi's `ToolResultMessage` does for every
tool that made calls: `{"calls": [{"id", "name", "arguments" or
"argumentsBytes", "status", "durationMs", "error"?}], "complete"}`. Such a
message also has
the rest of the result's `details`, when there are any, which do not
hold the record, as in Pi. Other `toolResult` messages have no `details`;
their details are in the `result` of `tool_execution_end`, where pipy
also keeps the record in `details.nestedCalls` (Pi's `result` has no
record).

```json
{"role":"toolResult","toolCallId":"call_1","content":[{"type":"text","text":"Script completed\nWall time 0.1 seconds\nOutput:\n2"}],"nestedCalls":{"calls":[{"id":"call_1/1","name":"read","status":"ok","durationMs":3.2,"arguments":{"path":"a.txt"}}],"complete":true},"isError":false}
```

### Canonical `--mode json` sequence (deterministic fake provider, no tools)

The leading `version` below is the pipy native-session-tree format version (see
above), not Pi's session version (Pi is currently at 3):

```text
{"type":"session","version":1,"id":"...","timestamp":"...","cwd":"..."}
{"type":"agent_start"}
{"type":"turn_start"}
{"type":"message_start","message":{"role":"system","content":"","sections":{"preamble":"..."},"toolsAdded":[...]}}
{"type":"message_end","message":{"role":"system","content":"","sections":{"preamble":"..."},"toolsAdded":[...]}}
{"type":"message_start","message":{"role":"user","content":[{"type":"text","text":"ROOT"}]}}
{"type":"message_end","message":{"role":"user","content":[{"type":"text","text":"ROOT"}]}}
{"type":"message_start","message":{"role":"assistant","content":[],"usage":{...},"stopReason":"stop"}}
{"type":"message_update","message":{...},"assistantMessageEvent":{"type":"text_delta","contentIndex":0,"delta":"SEEN:ROOT","partial":{...}}}
{"type":"message_end","message":{"role":"assistant","content":[{"type":"text","text":"SEEN:ROOT"}],"provider":"fake","model":"fake-tools","usage":{"input":0,"output":0,"cacheRead":0,"cacheWrite":0,"totalTokens":0,"cost":{...}},"stopReason":"stop"}}
{"type":"turn_end","message":{...},"toolResults":[]}
{"type":"agent_end","messages":[...],"willRetry":false}
{"type":"agent_settled"}
```

A prompt that [ran an extension command](#commands-in-a-prompt) started no
run: the header is then the only line. Otherwise the
one-shot run settles into idle exactly when it returns, so a single
payload-free `agent_settled` is emitted as the final line after `agent_end`,
matching Pi's `_runAgentPrompt` `finally`
(`agent-session.ts:534-541,1022-1034`) which `--mode json` forwards
(`print-mode.ts:104-106`). Because json mode is one-shot with no
steering/follow-up queue, the driver synthesizes the settle line directly (see
`run_json_mode`), just as the RPC server synthesizes its own queue-aware
`agent_settled`; the canonical automation projection never emits one, so there
is no double emit in either mode.

### System messages

Pi `9e05370b2` records the system prompt and the tool declarations in the
transcript. pipy does the same (SYS1a, SYS1b):

```json
{"role":"system","content":"","sections":{"preamble":"<pipy system prompt>","cwd":"<cwd>\n/path/to/workspace\n</cwd>"},"toolsAdded":[{"name":"read","description":"…","parameters":{…}}]}
```

- **When.** The first run of a session emits one with the whole prompt and
  every tool the model can call. It comes right after `turn_start`, before the
  user message, and it opens `agent_end.messages`. A later run emits one only
  when something changed:
  - its `sections` patch the named sections (`null` removes one);
  - `toolsAdded`/`toolsRemoved` list the tool delta (a changed definition is
    removed and added).
  A tool change inside a run (for example a tool loaded by another tool)
  emits a tools-only system message after that turn's `turn_start`. Fields
  that would be empty are omitted, and pipy messages carry no `timestamp`.
- **Sections.** The prompt is Pi's ordered sections (`buildSystemPromptSections`):
  the untagged `preamble` (pipy's default or custom prompt), then `addendum`, `project_context`, `skills` and `cwd`, each wrapped
  in a tag of its name, and pipy's `resume` block as a trailing custom
  section. Sections a run adds follow: the `mcp_servers` list of
  [MCP servers](mcp.md#the-servers-in-the-system-prompt) and what a
  `before_agent_start` handler sets. Empty optional sections are left out. Pi's `tools`/`rules`/`docs`
  sections are a backlog follow-on (SYS1c remainder).
- **Forced prompts.** A `before_agent_start` suffix is not recorded: it forces
  that run's prompt, and those requests collapse to it (Pi `16292398a`).
- **Declarations.** They are the tools the session can execute. A
  `before_provider_request` hook that narrows a request's tools hides them
  from that request's system messages too; one that replaces the system
  prompt forces it. Both are request-time projections, like Pi's.
- **Provider requests.** A model whose catalog row (or `models.json` compat)
  sets `supportsMidConvoSystemMessages` receives later system messages in
  place; every other model gets the replayed prompt out of band, as before
  (Pi's `collapseSystemMessages`). See
  [provider-catalog.md](provider-catalog.md) for the per-API shapes.
- **RPC.** `get_messages` returns the stored system messages (after a
  compaction, its checkpoint first). `get_session_stats.totalMessages` counts
  them too, over every stored entry as Pi does.

## (b) `--mode rpc`: Headless Stdin/Stdout JSONL Protocol

`pipy ... --mode rpc` starts a long-lived headless process. It reads one JSON
command per line on stdin, dispatches it, and emits JSON responses plus
asynchronous session events on stdout. The process stays alive until stdin EOF,
SIGTERM/SIGHUP, or an extension-requested shutdown. This mirrors `runRpcMode`
in `packages/coding-agent/src/modes/rpc/rpc-mode.ts`.

### Framing, correlation, and concurrency model

- Stdin and stdout both use strict **LF-only JSONL** framing (the same reader
  semantics as `attachJsonlLineReader` / `serializeJsonLine`; pipy implements an
  equivalent stdlib reader, splitting on `\n`, tolerating a trailing `\r`,
  preserving other Unicode separators inside strings).
- Each command may carry an optional `id: string`. The matching response echoes
  the same `id` so clients correlate request→response. Commands without an `id`
  still receive a response (with `id` absent/undefined). **Exception:** for an
  **unknown** command type Pi calls `error(undefined, ...)` — the input `id` is
  dropped, so an unknown-command error response carries no `id` even if the
  request had one (`rpc-mode.ts:665-668`). Clients must not rely on `id`
  correlation for unknown-command errors; pipy matches this behavior.
- Three classes of stdout objects:
  1. **Responses**: `{"type":"response","command":"<cmd>","success":true|false,...}`
     correlated by `id`.
  2. **Session events**: the full `--mode json` event vocabulary from (a),
     emitted asynchronously as the agent runs. These are **not** correlated to
     any command `id`.
  3. **Extension UI requests**: `{"type":"extension_ui_request","id":...,...}`
     correlated by their own `id` against `extension_ui_response` inputs.
- Output is serialized through a single writer so lines never interleave
  mid-record. Pi's stdout **backpressure** (`waitForRawStdoutBackpressure()`) is
  **selective, not per-line**: only normal **command responses**
  (`rpc-mode.ts:736-740`) and **parse-error** responses (`702-715`) await the
  writer drain before the next input line is handled. Asynchronous **session
  events** are fire-and-forget `output(event)` with no await
  (`rpc-mode.ts:353-355`), and the async **prompt-preflight `success`** response
  is also fire-and-forget (`398-402`). Pipy should mirror this: a single
  serialized writer, await drain on command/parse responses, and best-effort
  emission for streamed events and the prompt success. With stdlib only the
  writer is a blocking buffered `sys.stdout.buffer.write(...)` + `flush()` on a
  dedicated writer thread, or a bounded queue drained by the writer (see
  Invariants on asyncio).
- **Dispatch is not strictly serialized in Pi.** Each input line is dispatched
  via `void handleInputLine(line)` with no serial queue
  (`rpc-mode.ts:759-762`), so command handlers can overlap (e.g. a long async
  `prompt` while a later `get_state` resolves). Ordering of *responses* is
  therefore not guaranteed to match input arrival order. pipy **may** choose to
  serialize command handling (e.g. one-at-a-time dispatch with a queue) for
  determinism — but that is a pipy implementation decision, not Pi behavior, and
  it must still let `steer`/`follow_up`/`abort`/`extension_ui_response` reach the
  running prompt promptly rather than blocking behind it.
- `prompt` is **asynchronous**: the command returns its authoritative success
  response, with `data.disposition`, only when it is known what became of the
  prompt, and session events stream while the turn runs. All other commands resolve to a single response. `steer`,
  `follow_up`, and `abort` are accepted while a prompt is in flight (mid-turn).
- Client correlation reference: `packages/coding-agent/src/modes/rpc/rpc-client.ts`
  resolves a response when `data.type === "response" && data.id` matches a
  pending request, otherwise routes the line to event listeners.

### Command vocabulary (stdin)

Every command is `{ "type": "<name>", "id"?: string, ...args }`. The shipped
baseline set pipy accepts, with the response each produces, is:

Prompting / run control:

| Command | Args | Response `data` | Notes |
| --- | --- | --- | --- |
| `prompt` | `message: string`, `images?: ImageContent[]`, `streamingBehavior?: "steer" \| "followUp"` | `{ disposition: "started" \| "queued" \| "handled" }` | Async: answered when it is known what became of the prompt; events follow a `started` one. See [Commands in a prompt](#commands-in-a-prompt). |
| `steer` | `message: string`, `images?` | `{ disposition: "queued" }` | Mid-turn interrupt; queued/applied per steering mode. |
| `follow_up` | `message: string`, `images?` | `{ disposition: "queued" }` | Queue a message after the current run. |
| `abort` | (none) | none | Abort the current run. |
| `new_session` | (none) | `{ cancelled: boolean }` | Starts a fresh native session through the native transition owner; a supplied legacy `parentSession` is refused until a later lineage contract. |

`images` reach the provider only on a durable session
([durable RPC images](durable-rpc.md#images-de44n)); the non-durable
server accepts the field and sends the text alone.

State / introspection:

| Command | Args | Response `data` |
| --- | --- | --- |
| `get_state` | (none) | `RpcSessionState` (see below) |
| `get_messages` | (none) | `{ messages: Message[] }` |
| `get_session_stats` | (none) | `SessionStats` (see below) |
| `get_last_assistant_text` | (none) | `{ text: string \| null }` |
| `get_fork_messages` | (none) | `{ messages: [{ entryId, text }] }` |
| `get_commands` | (none) | `{ commands: RpcSlashCommand[] }` |

Model / thinking:

| Command | Args | Response `data` |
| --- | --- | --- |
| `set_model` | `provider: string`, `modelId: string` | the selected `Model` (error if not found) |
| `cycle_model` | (none) | `{ model, thinkingLevel, isScoped } \| null` |
| `get_available_models` | (none) | `{ models: Model[] }` |
| `set_thinking_level` | `level: ThinkingLevel` | none |
| `cycle_thinking_level` | (none) | `{ level } \| null` |

Queue modes:

| Command | Args | Response |
| --- | --- | --- |
| `set_steering_mode` | `mode: "all" \| "one-at-a-time"` | none |
| `set_follow_up_mode` | `mode: "all" \| "one-at-a-time"` | none |

Compaction / retry:

| Command | Args | Response `data` |
| --- | --- | --- |
| `compact` | `customInstructions?: string` | `CompactionResult` |
| `set_auto_compaction` | `enabled: boolean` | none |
| `set_auto_retry` | `enabled: boolean` | none |
| `abort_retry` | (none) | none |

Bash:

| Command | Args | Response `data` |
| --- | --- | --- |
| `bash` | `command: string` | `BashResult` (see below) |
| `abort_bash` | (none) | none |

Session ops (native session tree, `docs/session-tree.md`):

| Command | Args | Response `data` |
| --- | --- | --- |
| `switch_session` | `sessionPath: string` | `{ cancelled: boolean }` (rebinds on success) |
| `fork` | `entryId: string` | `{ text: string, cancelled: boolean }` (rebinds on success; `text` is the native owner’s bounded completion notice, never copied session content) |
| `clone` | (none) | `{ cancelled: boolean }` (clones current active branch; error if no current leaf) |
| `set_session_name` | `name: string` | none (error if name is empty after trim) |
| `export_html` | `outputPath?: string` | `{ path: string }` — deferred Pi-feature; may return an error response until implemented |

That is pipy's gated **31-command baseline** — `prompt`, `steer`,
`follow_up`, `abort`, `new_session`, `get_state`, `set_model`, `cycle_model`,
`get_available_models`, `set_thinking_level`, `cycle_thinking_level`,
`set_steering_mode`, `set_follow_up_mode`, `compact`, `set_auto_compaction`,
`set_auto_retry`, `abort_retry`, `bash`, `abort_bash`, `get_session_stats`,
`export_html`, `switch_session`, `fork`, `clone`, `get_fork_messages`,
`get_last_assistant_text`, `set_session_name`, `get_messages`, `get_commands`,
`get_entries`, `get_tree`. Each is a distinct command type and is counted.
(Plus `extension_ui_response`, which is an input control line, not a command.)

The two read-only session-inspection commands are now shipped and match Pi's
request/response shapes:

| Command | Args | Response `data` |
| --- | --- | --- |
| `get_entries` | `since?: string` | `{ entries: SessionEntry[], leafId: string \| null }`. With `since` present (Pi gates on `!== undefined`, so an explicit `null` is present too), only the entries **after** the matched id are returned; an id absent from the session errors with `Entry not found: <since>` (a `null` renders as `null`). |
| `get_tree` | (none) | `{ tree: SessionTreeNode[], leafId: string \| null }`. Each node is `{ entry, children[], label?, labelTimestamp? }` (label keys omitted when unset); children are timestamp-ordered. |

`get_entries` and `get_tree` capture a coherent `(entries, leaf)` snapshot under
the session-tree write lock: `leafId` always names an entry present in the
captured **full** entries snapshot, and that snapshot is never ahead of the leaf
(matching Pi's atomic synchronous read even while a turn appends). Note this
coherence is over the full snapshot, not the `since`-filtered response — as in
Pi, `get_entries` with `since` returns only the entries after the match, so
`leafId` need not appear in that slice (e.g. `since` equal to the current leaf
yields an empty list, and branching can place the leaf before the slice).
`get_tree`'s deep, linear-history payload is serialized with a depth-safe
iterative encoder so an arbitrarily long session cannot fail encoding.

Pi emits `agent_settled` once after the full run is idle, including automatic
retries, auto-compaction retries, and queued continuations (its `_runAgentPrompt`
drains all queued steer/follow-up in-turn, then emits a single `agent_settled` in
its `finally` after the final `agent_end`). pipy now emits `agent_settled` on the
`--mode rpc` stream at the matching boundary: after an `agent_end` whose settle
reserved no queued message — the true-idle boundary (`_turn_active` is `False`
and both queues are empty, the same idle definition `get_state`'s `isStreaming`
and the EOF drain use). Because pipy delivers one queued steer/follow-up per run
boundary as a separate run, a boundary that reserves the next message emits **no**
`agent_settled` (a new run continues, exactly as Pi does not settle mid-turn);
`agent_settled` fires only when the session reaches idle. It carries no payload
fields. pipy also emits `agent_settled` on the `--mode json` one-shot stream: that
driver is single-prompt with no steering/follow-up queue, so the whole run drains
to idle exactly when it returns and the driver writes the settle line as the final
line after `agent_end` (in a `finally`, mirroring Pi so it fires even on error).
Each mode synthesizes its own settle line at its own idle boundary — the
canonical automation projection never emits one — so neither stream
double-emits. The extension-surface `agent_settled` hook is also shipped: the
tool-loop composition fires it independently at true idle, after the canonical
automation projection. It intentionally remains separate from the JSON/RPC
protocol event so mode-owned serialization cannot double-emit.

Within the 31-command baseline, pipy command names match Pi so baseline clients
drive pipy unchanged. Commands in the
accepted baseline that target unavailable features (e.g. `export_html`, or
model/thinking ops on a single-provider build) must return a well-formed **error
response**, never a crash or an unknown-command response.

### Response envelope

Success: `{ "id"?, "type": "response", "command": "<cmd>", "success": true, "data"?: <obj> }`
(omit `data` when the command has no payload).

Error (any command may fail):
`{ "id"?, "type": "response", "command": "<cmd>", "success": false, "error": "<message>" }`.

Unknown command: `{ "type": "response", "command": "<type>", "success": false, "error": "Unknown command: <type>" }`.

Unparseable stdin line:
`{ "type": "response", "command": "parse", "success": false, "error": "Failed to parse command: <detail>" }`.

The `error` string carries no secrets/tokens; it is a bounded human-readable
message (it may contain command/model identifiers and tool/bash error text,
which is in-scope full-content for this surface).

### `RpcSessionState` (`get_state` data)

```json
{
  "model": { "provider": "...", "id": "...", "...": "..." },
  "thinkingLevel": "off|minimal|low|medium|high|xhigh|max",
  "isStreaming": false,
  "isCompacting": false,
  "steeringMode": "all|one-at-a-time",
  "followUpMode": "all|one-at-a-time",
  "sessionFile": "/path/to/native-session.jsonl",
  "sessionId": "<uuid>",
  "sessionName": "<name|undefined>",
  "autoCompactionEnabled": true,
  "messageCount": 0,
  "pendingMessageCount": 0
}
```

`SessionStats` (`get_session_stats`): `sessionFile`, `sessionId`,
`userMessages`, `assistantMessages`, `toolCalls`, `toolResults`,
`totalMessages`, `tokens: { input, output, cacheRead, cacheWrite, total }`,
`cost`, `contextUsage?`. As in Pi's `getSessionStats`, every counter and total
covers every stored entry of the session file: all branches, and history a
compaction dropped from the context (USAGE1). `tokens`/`cost` sum the `usage`
stored on each assistant message (`input` is uncached input; `cost` uses the
row's catalog rates, COST1), so they survive a resume and a model switch.
pipy omits `contextUsage`, and records no usage for compaction or branch
summaries.

`BashResult` (`bash`): `output: string` (combined stdout+stderr, possibly
truncated), `exitCode: number | undefined`, `cancelled: boolean`,
`truncated: boolean`, `fullOutputPath?: string`.

### D7a shipped contract

Each accepted `bash` command
has one fresh cancellation event and one exact, private operation identity. The
RPC owner registers that pair under its existing RPC lock before the worker can
start or spawn a child. `abort_bash` marks every currently registered operation
as abort-requested and snapshots its event under that lock, releases the lock,
signals the snapshot, and always writes its own correlated success response,
including while idle. It never promises that its response is ordered before or
after any asynchronous `bash` terminal response.

The worker checks its own event before spawn: an abort that wins there spawns no
child and returns its one correlated `BashResult` with `cancelled: true` and
`exitCode: null`. A started direct child gets a new process session, keeps
`shell=False`, the current resolved allowlist/cwd/path policy, scrubbed
environment, and separately captured stdout/stderr. Explicit abort and timeout
both terminate the complete process group, drain output that is available, and
reap the direct child. Explicit abort returns `cancelled: true, exitCode: null`;
timeout returns `cancelled: false, exitCode: null`; ordinary completion returns
`cancelled: false` with its integer exit code. Preflight rejection and spawn
failure retain their current response treatment unless D7a1 evidence requires a
separately reviewed correction.

Abort marking and terminal-outcome fixation are ordered by the same RPC lock.
Before a worker writes its terminal response, it fixes that exact operation's
outcome and unregisters (or terminally marks) its exact identity under the lock.
An abort request marked before that fixation wins, including when the sandbox
deadline expires concurrently or timeout cleanup is already underway; the fixed
wire result is explicit cancellation. If timeout or ordinary completion fixes
the outcome first, a later abort snapshot cannot include the retired operation
or change its result. This rule keeps the operation registered until fixation
and gives simultaneous timeout/abort tests a deterministic winner.

The response write happens outside the lock and exactly once. The RPC lock never
covers spawn, wait, group termination, drain, reaping, worker join, JSONL
writing, or callbacks; the JSONL writer remains the sole stdout serialization
owner. EOF still joins bash workers. The bounded, secret-redacted combined
stdout/stderr projection remains unchanged. This implementation adds neither
incremental bash updates (D7b), bash IDs, history persistence, cross-process
coordination, nor a model-tool or sandbox-policy change.

### D7b incremental direct-bash output contract

Direct RPC `bash` emits correlated incremental output only for an **accepted**
command. It emits zero or more asynchronous Pi-shaped records:

```json
{"type":"bash_execution_update","id":"<request id>","delta":"<append-only text>"}
```

`id` is the original optional request ID and is omitted when the request had no
ID. There is no public operation ID, stream label, sequence number, timestamp,
completion field, `fullOutputPath`, persistence record, or new generic event
surface. `delta` is append-only, never a cumulative snapshot. Updates and all
other RPC output use the sole `JsonlWriter`; concurrent operations and session
events may interleave at record boundaries, but a JSONL record never interleaves
mid-line.

The sandbox callback performs only bounded, nonblocking admission or
coalescing of already-safe deltas into a private relay owned by that exact RPC
operation, then returns. It never calls the blocking `JsonlWriter`. The relay's
pending state is bounded by the same finite per-stream payload budgets as its
updates; it may coalesce admitted deltas but may not grow an unbounded queue of
records. A separate RPC-owned emitter drains the relay through `JsonlWriter`.
Thus a blocked stdout writer cannot prevent timeout/abort polling, process-group
escalation, pipe draining, or direct-child reaping in the sandbox.

For one operation, every admitted update precedes that operation's one terminal
`bash` response in writer order. After `run_command` returns with process cleanup
complete, the worker closes that operation's relay and waits for every admitted
update write before it fixes/retires the exact RPC operation and writes the
terminal response. The callback admits nothing after sandbox return, operation
fixation or retirement, a terminal response, pre-spawn cancellation, preflight
rejection, spawn failure, EOF disposal, or into a later operation that happens
to use the same request ID. Callback admission, relay emission, and JSONL writes
remain outside the RPC state lock; `JsonlWriter` keeps its existing
blocking/backpressure behavior.

Termination request and termination finalization are distinct. A timeout or
explicit abort may request group cleanup while the sandbox continues to drain
safe complete records; those records may be admitted and emitted before
`run_command` returns and before operation fixation. Once cleanup returns and
the relay closes, no new update may publish. The relay drain still completes
before the terminal response.

The terminal `BashResult.output` remains authoritative. It keeps the current
separate-stream `stdout + stderr` shaping, complete-stream redaction and
truncation semantics, and `truncated` flag. Selector readiness only determines
which eligible callback is observed next; update deltas are not promised to
concatenate byte-for-byte to terminal output.

Pipy deliberately gates update privacy more strictly than Pi. The sandbox must
never send a raw selector chunk, partial line, or unclassified prefix to the
callback. It buffers stdout and stderr independently by raw bytes, commits only
LF-delimited records, then decodes committed bytes with UTF-8 replacement and
applies the existing complete-line secret classifier and redaction. A CR before
LF is content, never framing. An ordinary or redacted LF-delimited update
retains its source LF only when that LF fits its stream budget. A final
unterminated fragment is eligible for classification only after `os.read`
returns EOF for that exact stream; a short read, direct-child exit, timeout or
abort request, and SIGTERM do not make a fragment safe to publish. That EOF
fragment has no LF. A secret-shaped line emits only `[redacted: secret-shaped
content]`; a decisive suffix split across reads cannot expose its prefix. A
split UTF-8 code point likewise cannot make an invalid update string.

`CommandPolicy.max_output_bytes` is both the per-stream serialized-delta budget
and the maximum pending unterminated raw-line size. The budget is the UTF-8 byte
length of the emitted `delta` payload after shaping, excluding the outer JSONL
envelope and request ID. Ordinary text, redaction markers, retained LFs, and
opaque markers all consume that stream's budget except for one stable exhausting
marker. Each stream's total emitted `delta` payload is bounded by
`CommandPolicy.max_output_bytes` plus at most one such marker: either
`... (truncated)` or `[output update suppressed: overlong line]`, never both.
When a classified safe line would cross its remaining budget, the sandbox clips
only already-classified safe text at a UTF-8 code-point boundary, emits the
stable `... (truncated)` marker, and immediately exhausts/suppresses that
stream. A secret marker is never an over-budget marker: it is emitted with its
LF when both fit, without its LF when only the marker fits, and otherwise the
stream is suppressed without emitting the line. If an unterminated raw line
exceeds the pending cap before classification, the sandbox emits exactly one
`[output update suppressed: overlong line]` marker for that stream, immediately
exhausts/suppresses that stream, discards bytes from it through its next LF or
EOF, and never emits its prefix. The other stream continues under its own
budget. In particular, repeated short secret lines cannot emit unbounded
redaction markers. These update limits do not change the terminal result's
independent full-stream redaction/truncation behavior.

Coverage proves paced real output produces correlated
updates before exactly one terminal response; an absent request ID omits `id`;
concurrent operations remain correctly correlated and JSONL stays parseable;
split-read secrets and UTF-8 are safe; CR/LF and EOF-fragment framing are exact;
secret lines emit only the redaction marker; repeated secret lines under a tiny
budget remain bounded; huge unterminated lines, including a tiny-budget case,
remain bounded with one opaque marker and no prefix; each stream's cumulative
serialized-delta payload remains within its budget plus at most one exhausting
marker, never both markers;
stdout/stderr selector order does not override terminal authority; and explicit
abort, timeout, both abort versus fixation orders, EOF joining, and
late/successor callback attempts allow only safe pre-terminal updates. A
deliberately blocked writer must still permit abort and timeout to terminate and
reap the child before writer release, then drain admitted updates and the one
terminal response in order. Existing allowlist, cwd, environment, redaction,
and terminal-result coverage remains unchanged.

`CompactionResult` (`compact`): `summary: string`,
`firstKeptEntryId: string | null`, `tokensBefore: number`, `details?: object`.
The ID is `null` only for an explicitly non-persistent native session; a
persistent session requires the exact retained durable entry ID.

`RpcSlashCommand` (`get_commands`): `name: string`, `description?: string`,
`source: "extension" | "prompt" | "skill"`, `sourceInfo?: object`. As in Pi
the list holds the extension commands (with `/mcp` while MCP is on), then
the prompt templates, then the skills (`skill:<name>`): what a `prompt`
[runs or expands](#commands-in-a-prompt). pipy's custom commands
(`.pipy/commands`) are listed with the templates, as `prompt`, since they
expand the same way. Different from Pi: `sourceInfo` has only `path`, the
file's path as pipy shows it (relative to the workspace, or
`<global>/...`), or the extension that registered the command; `/mcp` has
none.

### Mid-turn steering, follow-up, and abort

Active-run `abort` now reaches canonical model-tool execution as well as provider
and semantic-summary requests. Headless model tools receive the existing
cancellation event, ordered completion/cancellation and bounded worker cleanup.
A completed tool result/effect is retained when completion wins; late success is
discarded when cancellation wins. Arbitrary extension tools remain cooperative.
This does not change reservation, settlement, queued steering/follow-up or abort
clearing. The separate direct RPC `bash` command has its own exact-operation
cancellation boundary described with `BashResult` above.

While a `prompt` run is in flight:

- `steer` injects a message into the running run subject to `steeringMode`
  (`all` applies every queued steer; `one-at-a-time` applies one per
  opportunity). The change is observable on stdout as a `queue_update` event.
- `follow_up` enqueues a message to run after the current run settles, subject
  to `followUpMode`; also observable via `queue_update`.
- `abort` cancels the active run; the run emits its terminating `message_end` /
  `turn_end` / `agent_end` events and the `abort` response resolves. As in Pi,
  the terminating assistant message keeps the text streamed so far and carries
  `"stopReason":"aborted"`; a provider failure ends with `"stopReason":"error"`
  and `errorMessage`. Every assistant message carries `stopReason` (`stop`,
  `toolUse`, `aborted` or `error`). The stopped message is stored in the
  session and returned by `get_messages`, but never replayed in an ordinary
  provider request. Private summaries may quote its unfinished partial text as
  data, excluding thinking and unexecuted call payloads. Attempted-file metadata
  can include partial stopped paths without claiming execution. Newly stopped tool-call
  arguments are recoverable JSON values (or `{}` on malformed/non-finite input),
  rather than raw prefixes; old saved entries are unchanged. Interrupting tools
  settles their paired results, then ends a new empty aborted assistant lifecycle
  without another provider request.
  Every assistant message also carries Pi's `usage` object (`input`,
  `output`, `cacheRead`, `cacheWrite`, optional `cacheWrite1h`/`reasoning`,
  `totalTokens`, `cost{input,output,cacheRead,cacheWrite,total}`; zeros for
  an aborted turn or a message stored before USAGE1) and, when known, the
  `provider` and `model` that answered. An answer from an Anthropic
  mid-conversation effort model also carries Pi's `providerThinkingLevel`
  (the effort it was asked for; SYS1c, also on an aborted or failed
  answer), which later requests replay. A durable answer also carries Pi's
  `thinkingLevel`, the level its request asked for (U50), when the host
  asked for one; nothing replays it. The message's `content` is Pi's
  ordered content: `thinking` blocks (with `thinkingSignature` and
  `redacted` when set), `text` blocks (`textSignature`) and `toolCall`
  blocks (`thoughtSignature`), and the message carries Pi's `api`. The
  streamed `message_update` partial carries a zero `usage` and the text and
  thinking streamed so far; a reasoning delta is a `thinking_delta` event
  (pipy emits no `*_start`/`*_end` events). `message_start` carries no
  `providerThinkingLevel`: pipy's Anthropic adapter picks the effort inside
  its (non-streaming) request. pipy does not emit Pi's `responseModel`,
  `responseId` or `timestamp`.
- `prompt` itself may carry `streamingBehavior: "steer" | "followUp"` so a
  prompt sent during an active run is treated as a steer or follow-up.

**pipy implementation note (documented boundary).** The list above is Pi's
in-turn-injection target. pipy's current `--mode rpc` does not inject a message
into the model context of the *already-running* turn; instead `steer` and
`follow_up` are **queued during the active run and delivered as the next run(s)
after it settles**, exactly **one message per turn boundary, steering first**
(follow-up only once steering is empty); the delivered run's `agent_end` is the
next boundary that drains the following message. `steeringMode`/`followUpMode`
are accepted and reported in `get_state`, but pipy's after-turn delivery is
uniformly one-per-boundary (a documented simplification of Pi's in-turn `all`
vs `one-at-a-time` application). Every enqueue/drain is observable via
`queue_update`, the queues remain the single source for `pendingMessageCount`
(nothing is bulk-pushed behind the queue's back), and they are always consumed
and cleared — never reporting stale pending messages.
`abort` cancels the active run and **discards queued steering for that run** (it
targeted the aborted turn); queued follow-ups, which are meant to run after,
remain and drain next. This is a deliberate pipy-owned simplification of Pi's
mid-turn injection: queued input still reaches the model promptly (on the next
turn) and the queue stays truthful, without re-entering a live provider turn. A
callback-capable abort latch synchronously signals the active
`ProviderTurnExecutor` when the RPC boundary accepts the command; callback
registration completes before that RPC provider turn may start, so an accepted
abort cannot lose to later provider completion merely because a polling waiter
woke late. The native control owns active/idle state, queue reservation,
`agent_settled` admission, and the fresh latch for the next run. A
`prompt` sent while a run is active is likewise routed to the observable queue by
its `streamingBehavior` (`steer` -> steering queue, otherwise the follow-up
queue) rather than being silently deferred, so it appears in `queue_update`/
`pendingMessageCount`. True in-turn injection of a message into the
already-running provider turn remains a follow-on.

Reserved RPC steering/follow-up travels through the canonical queued-input port
as one `AgentQueuedInput` containing both full content and its closed delivery
kind. Both post-run reservation and an idle blocking-input wake preserve that
whole value; there is no separate last-kind side channel. Consequently text
beginning with `/` or `!` is still a provider-visible queued prompt when
delivered; it never re-enters local slash-command or shell-shortcut dispatch.

### D5a3 shared-control adoption

D5a3 replaces the former transport-owned active flag, queues, abort latch and
reservation helpers with the internal native session control specified in
[`docs/sdk.md`](sdk.md#d5a3-shared-native-control-and-rpc-adoption-contract).
This is split into a native seam (D5a3a) and one atomic RPC reader/writer
migration (D5a3b). D5a3b is the atomic adoption point: no RPC payload queue,
reservation or cancellation latch remains after that migration.

RPC keeps command parsing and correlation, JSONL output, protocol projection,
the wake/EOF channel and its direct-bash state. The native queue becomes the only
authority for active/reserved state, steering/follow-up payloads, pending counts,
exact claims, promotion and accepted cancellation. The channel then carries
only wake/EOF coordination; it may carry one immutable claimed-run capability
through worker delivery, but it cannot retain another payload queue or rebuild
content/kind from line framing. A redundant wake (for example a `follow_up`
admitted before the worker claimed an idle `steer`, followed by run-end
promotion of that follow-up) finds no reservation and is ignored; only channel
EOF ends the worker, so the session keeps accepting runs and `compact` after
such an interleaving.

One outer admission/publication gate serializes RPC control commands with the
run-end and true-idle protocol boundaries. The fixed lock order is that gate,
then the existing coding-effects RLock. Queue access returns an immutable
transition before any response/event write, channel wake, callback or latch
signal. No code may enter the outer gate while it still holds the coding-effects
lock. The JSONL writer remains the sole line-serialization owner.

An RPC worker must finish native composition and publish the bound control,
abort view and true-idle readiness callback before the reader accepts run-control
commands. A private one-shot bridge carried by the existing abort/input-side
composition path publishes success or failure exactly once and always unblocks
the reader. Repeated or contradictory publication fails closed. A failed startup
accepts no provisional prompt.

The same bridge attaches one exact queue claim to the worker's selected run.
The synchronous internal AgentRunSettled observer consumes that ordinary-run
capability once; it may
not settle an unnamed “current” reservation. Missing, duplicate, cross-worker or
token-mismatched consumption closes the worker/session. If a claimed run fails
before AgentRunSettled, cleanup settles that same claim once while preserving the
primary failure. At internal canonical AgentRunSettled, the exact ordinary run
claim settles and any successor reserves atomically;
the end record is written under the outer gate, followed by one `queue_update`
from the promoted snapshot. The gate is then released and the successor is
woken, so the observable order is `agent_end → queue_update → next agent_start`.
This boundary never emits protocol `agent_settled`.

The protocol idle line moves to the controller's later readiness callback, after
the extension settled hook, outbox drain and re-poll find no next work. Under the
same outer gate it rechecks native active/pending state before writing. If a
command was admitted first, no stale idle line is emitted; if the idle line was
written first, the later command is ordered after a real idle boundary. This
preserves the public one-idle-event contract without confusing one canonical run
with the full product idle cycle.

EOF remains transport-owned: stop intake, wait up to the existing drain bound
for native active/pending work, signal channel EOF once, then keep the existing
worker and bash joins. D5a3 changes no JSONL shape, command id, queue mode
simplification, full-content privacy rule, direct-bash policy, model/thinking,
compaction, retry, session replacement or public SDK lifecycle behavior.

### Session switching, fork, clone

D6b3 routes `switch_session`, `fork`, `clone`, and `new_session` through the
already-reviewed native transition owner. RPC calls the composed native
`SessionTransitionCoordinator` port composed in wiring; RPC may parse paths and
project correlation, but does not load/create trees, own the canonical registry
or lease handoff, fire lifecycle, or retain a parallel active tree. The native
owner sends the extensions `session_shutdown` and `session_start` for a
completed transition, as Pi does, with `reason` `new`, `resume` or `fork`
([event hooks](extension-api.md#event-hooks)).
`new_session`, `switch_session`,
`fork`, and `clone` map respectively to native fresh replacement, strict
existing replacement, entry-selected fork, and current-leaf clone.
`new_session.parentSession` is not adopted until a later separately reviewed
lineage contract; D6b3 refuses a supplied value rather than inventing parent
authority.
A completed operation closes the session's MCP servers and starts them again
from the `mcp.json` files, as `/new` does in a terminal
([MCP: reloading](mcp.md#reloading)).

Every accepted RPC session operation is atomically admitted and settled by the existing
native control with the same true-idle/abort boundary as other control commands.
It returns one correlated response: completed or same-target no-op projects
`{ cancelled: false }`; the stable native `extension_refusal` projects
`{ cancelled: true }`; input/strict-load/lease/rebuild failures use the existing
correlated error envelope. For a successful transition, RPC rebinds its event
subscription and headless extension-UI context exactly once, after the native
owner's active-target publication, then emits the response. Refusals cause no
rebind. No transport queue reservation, pending input, cancellation signal, UI
handle, or late completion from the retired tree may reach the adopted tree.
The exact native result remains the authority for session id/path/leaf; RPC only
projects its Pi-shaped response and events.

A prepublication transition error leaves the RPC lifetime and old target usable.
A postpublication rebuild error is fatal to that lifetime: RPC writes its one
correlated error for the accepted command, accepts no successor command, and
retires the native controller, whose lifetime finishes its bound neutral lease
slot so an inconsistent tree/history pair cannot run. The published target file remains
durable, and a later explicit reopen rebuilds it through the ordinary strict
path. Native wiring claims and binds the RPC lifetime's initial persistent tree
before it accepts input; all later target claims use that same slot and registry.


### Bash, model, and thinking controls

- **Direct bash.** The RPC `bash` worker calls `command_sandbox.run_command`
  with its own `CommandPolicy`, and returns a bounded, secret-scrubbed
  `BashResult`. Each accepted operation has a fresh cancellation event,
  process-group lifecycle, exact
  terminal-result retirement, and idle-success `abort_bash`. It preserves the
  direct sandbox's current allowlist, resolved workspace/cwd/path policy,
  scrubbed environment, `shell=False`, separate stream capture, bounded
  secret-redacted projection, JSONL serialization, and EOF joining. The model
  tool loop continues to use its separate `BashTool` executor and model-tool
  policy path; D7a does not route direct RPC bash through it or broaden either
  policy. D7b's planned incremental records are callback-driven, correlated by
  the optional RPC request ID, and line-gated before publication; they add no
  stream/event infrastructure or model-tool behavior.
- **Model and thinking controls.** RPC routes catalog-backed controls through
  the existing provider-mutation owner. `get_available_models` returns each
  locally available, tool-capable catalog selection and the active custom
  selection when needed; every model projection is exactly `{ "provider":
  string, "id": string }`. `set_model` and `cycle_model` rebuild and atomically
  publish the provider for the next request. Re-selecting the active pair is a
  no-op success. Cycling honors effective `enabledModels` scope and reports
  `isScoped`; a singleton yields explicit `null`.
- Changes are idle-only: construction happens before the final native-control
  gate and an admitted prompt wins any race, leaving the live binding unchanged.
  A model switch keeps provider-visible history (Pi `setModel`) and resets
  usage; a thinking-only refresh retains both. Supported effective thinking changes append one durable
  entry, write the correlated response, then emit `thinking_level_changed`.
  No-op changes emit no event, and no model-change event exists.
- An injected provider without `NativeReplProviderState` is a static singleton:
  selecting its current model succeeds, cycles return `null`, state reports
  `off`, and unsupported non-off thinking levels fail. Live credentials and
  provider-side acceptance remain unverified dogfood checks.

### Compaction

Current build: `compact` is an idle-only native worker operation. It runs the
same semantic owner as terminal `/compact`, returns its full-content result after
`compaction_start`/`compaction_end`, and uses the exact native abort claim rather
than a transport flag. `set_auto_compaction` writes the real effective
`compaction.enabled` policy through the settings owner; `get_state` projects that
policy and guarded compaction activity. Automatic preflight compaction emits
`threshold` for legacy message/byte pressure and `overflow` for known-window
estimated pressure. `set_auto_retry` accepts an exact boolean and changes the
effective `retry.enabled` setting through its precedence-aware owner; an
already captured provider request keeps its immutable policy and the next
request observes the change. `abort_retry` cancels only an active ordinary
canonical retry phase (backoff, reissue admission, or reissued provider work).
It is a successful no-op outside that exact phase. Canonical
`auto_retry_start`/`auto_retry_end` ordering remains authoritative, and retry
activity is intentionally not added to `get_state`.

The selected D5c contract keeps all summary policy in the existing native owner.
RPC admits `compact` only at true idle as a typed operation in the same native
active slot used by prompts, then the native worker claims and settles its exact
token. Busy requests fail without events. The command is asynchronous from the
reader's perspective, so `abort`, state queries, and queued prompts remain
responsive while the private summary request runs. No literal `/compact` line,
second queue, or transport-owned compaction state is introduced.

For an admitted manual operation, output order is `compaction_start`, exactly
one `compaction_end`, then the correlated `compact` response. A successful end
event and response contain the same `CompactionResult`. Refusal or generation
failure has no result and is followed by an error response. Cancellation has
`aborted: true`, no result/error message, and an error response. If state was
accepted but its durable append failed, the end event includes that accepted
result plus a fixed persistence error, the response fails, and later state uses
the accepted in-memory cut. `willRetry` is false for every D5c event.

`customInstructions` must be absent or a string. Nonempty text is preserved as
additional private summary focus; it is not a user message or archive record.
Automatic request-preparation compaction emits the same event pair only for a
real selected attempt: legacy message/byte pressure uses `threshold`, and a
known-window estimated preflight overflow uses `overflow`. Pipy has no
post-response compact-and-retry path, so this reason does not imply a retry.
Automatic lifecycle records always use `result: null`, including an accepted
cut whose durable append fails; automatic summary content and other private
summary details never enter JSONL.

`set_auto_compaction` accepts an exact boolean and mutates
`compaction.enabled` through a precedence-aware `SettingsManager` operation. An
equal effective value is an idempotent success. Otherwise the owner writes an
explicit trusted-project value when that layer currently supplies the setting,
or the global fallback when no higher writable layer supplies it. A conflicting
CLI/environment override is immutable for this command and causes a correlated
refusal with no file write. Successful responses therefore agree with both the
effective automatic policy and `get_state.autoCompactionEnabled`. `get_state`
also reads a guarded native compaction-activity projection; it reports manual
compaction as compacting but not streaming, and automatic compaction as both.
The detailed ownership, cancellation, privacy, and lock-order rules are in the
[D5c SDK contract](sdk.md#d5c-rpc-compaction-control-adoption-contract).

### Retry controls

The current build projects canonical D4a retry events for every provider's
retryable turn failures (DF1-F4 widened them from prepared OpenAI-Codex
requests to Pi's agent-level retry for all providers). As in Pi,
`auto_retry_start` is emitted once per retry and `auto_retry_end` once per
sequence; an intermediate failed retry completes its error assistant/turn and
`agent_end(willRetry=true)` before the next `auto_retry_start`. Actual retry
admission starts a fresh agent/turn/assistant lifecycle and resets partial text. D5d adopts the remaining controls without
creating another retry owner. `set_auto_retry` accepts an exact boolean and writes
the effective `retry.enabled` setting through the precedence-aware settings owner:
an equal value succeeds without a write, an explicit trusted-project value stays
in that layer, the global layer is the fallback, and a conflicting CLI/environment
override produces a correlated error. A request that has captured its immutable
policy keeps it; the next capture observes a successful change.

`abort_retry` addresses only the exact active ordinary retry phase. That phase
starts before `auto_retry_start`, spans backoff, reissue admission, and the
reissued provider request, and retires atomically with result fixation (before
`auto_retry_end` when the sequence ends there, or before the next
`auto_retry_start` when another retry follows). If abort wins, the end event is
unsuccessful (`Retry cancelled`), no later attempt starts, and normal
cancelled-run events follow. If retirement wins, the command is a successful
no-op; it cannot cancel the surrounding ordinary provider phase,
queued/promoted input, or a later run. The command also succeeds as a no-op
when no retry is active. Response correlation does not
promise ordering against asynchronous event output. `get_state` has no retry
activity field. Generic run abort retains auxiliary cancellation; dedicated
summary retries do not activate the ordinary retry lease. See the
[D5d SDK contract](sdk.md#d5d-rpc-retry-control-adoption-contract).

### Extension UI request/response channel

Pi sends the user interaction of an extension to an RPC client: an
`extension_ui_request` on stdout, answered where an answer is expected by an
`extension_ui_response` on stdin with the same `id` (`rpc-types.ts`
`RpcExtensionUIRequest`, Pi's `docs/rpc-extension-ui.md`). pipy does the
same for every extension: in RPC mode `ctx.has_ui` is true and an
extension's `ctx.ui` sends these requests, as does pipy's own `/mcp`.

| `method` | Request fields | Expected response | Sent for |
| --- | --- | --- | --- |
| `select` | `title`, `options: string[]`, `timeout?` | `{ value }` or `{ cancelled: true }` | `ctx.ui.select`; `/mcp login`, `logout` and `reconnect` without a server name, when several servers qualify (`title` is `MCP server`). |
| `confirm` | `title`, `message`, `timeout?` | `{ confirmed: boolean }` or `{ cancelled: true }` | `ctx.ui.confirm` |
| `input` | `title`, `placeholder?`, `timeout?` | `{ value }` or `{ cancelled: true }` | `ctx.ui.input`; `/mcp login`: the pasted redirect URL of a sign-in. |
| `editor` | `title`, `prefill?` | `{ value }` or `{ cancelled: true }` | `ctx.ui.editor` |
| `notify` | `message`, `notifyType: "info"\|"warning"\|"error"` | (none) | Every notice of an extension command or hook (`ctx.ui.notify`), and the notices of [MCP](mcp.md): the status and messages of `/mcp`, the startup report, changes of extension-registered servers. pipy's own diagnostics (lines that start with `pipy:`, a tool warning such as an unavailable `codemode`) stay on stderr. |
| `setStatus` | `statusKey`, `statusText?` (absent clears it) | (none) | `ctx.ui.set_status` |
| `setWidget` | `widgetKey`, `widgetLines?` (absent clears it), `widgetPlacement: "aboveEditor"\|"belowEditor"` | (none) | `ctx.ui.set_widget` with a list of strings or `None`; a component factory is not sent. |
| `setTitle` | `title` | (none) | `ctx.ui.set_title` |
| `set_editor_text` | `text` | (none) | `ctx.ui.set_editor_text` and `ctx.ui.paste_to_editor` |

Every request also has `type: "extension_ui_request"` and an `id` (a UUID).
A `timeout` (milliseconds) is sent when the extension gave one
(`ctx.ui.select(title, options, timeout=5000)`): when it passes, pipy ends
the dialog with its default (`None`, or `False` for `confirm`), and a later
response is ignored. What needs the terminal does nothing in RPC mode, as in
Pi: the working message and indicator, the header and footer, `custom()`,
the hidden-thinking label; `get_editor_text()` returns `""` and switching the
theme fails with `Theme switching not supported in RPC mode`.

A notice is sent when it is produced, so a command's notices come before
the `prompt` response that says `handled`. The notices of MCP servers, such
as the startup report, are sent while the session waits for a command, so a
client gets the report without sending anything; one that arises during a
run is sent after it.

Input control line (stdin, not a command):
`{ "type": "extension_ui_response", "id": "<request id>", ... }` with
`{ value: string }`, `{ confirmed: boolean }` or `{ cancelled: true }`. A
response whose `id` no request waits for is ignored. A dialog waits until it
is answered or its timeout passes; the thread that asked does nothing else
meanwhile (for a command or a hook that is the session), and a `prompt` sent
then is queued. The end of the input (stdin EOF) ends every waiting request
as cancelled. An `input` of `/mcp login` also ends unanswered when its
answer is no longer wanted, which for a sign-in is when the browser came
back.

pipy reads stdin from the start, and answers are delivered as they arrive,
also while a command waits: a dialog of a `session_start` hook, or of a hook
that a `new_session`, `switch_session`, `fork` or `clone` runs, gets its
answer. Other commands sent meanwhile wait their turn.

Different from Pi: a dialog's `signal` option does not exist; an RPC `abort`
ends the waits of `/mcp` but not an extension's dialog. A session whose
startup (with its `session_start` hooks) takes longer than 120 seconds, for
example because a dialog there is not answered, fails to start.

### Extension errors

Pi reports what an extension did wrong through one listener per mode
(`onError`). In RPC mode that is an object on stdout, not a response:

```json
{"type": "extension_error", "extensionPath": "command:deploy", "event": "command", "error": "no target"}
```

pipy sends it for an extension command that a `prompt` ran and that raised
(`extensionPath` `command:<name>`, event `command`, `error` the exception's
text), and for a server an extension registered that nothing connects
because MCP is off (`extensionPath` the extension's path, event
`register_mcp_server`; see [MCP](mcp.md)). Other extension failures (a hook
that raises, a tool that fails) are reported as before, on stderr.

### Lifecycle and shutdown

- The process runs until: stdin `end`/EOF (graceful shutdown), SIGTERM (exit
  143) or SIGHUP (exit 129), or an extension shutdown request after the current
  command settles.
- On shutdown pipy unsubscribes event listeners, disposes the runtime, flushes
  stdout (except on SIGTERM), and exits. It joins tracked direct-bash workers;
  explicit abort and timeout terminate their child process groups before the
  terminal response is written. At the end of input it first waits, without
  a limit, for an extension command that a `prompt` started during a run
  (its dialogs end with their default) and writes that prompt's response.
- The end of input lets the run in flight and the queued messages finish
  first. SIGTERM and SIGHUP do not: the run and the running direct-bash
  commands are aborted and queued steering and follow-up messages are
  dropped, as Pi disposes its runtime at once. In a durable session the run is
  cut instead, and the next open [resumes it](durable-rpc.md#reconnect-eof-and-kills).

## Commands in a prompt

The prompt of `--print` and `--mode json` and the `message` of an RPC
`prompt` are handled as Pi's `AgentSession.prompt` handles them. They are
not lines typed into a session.

1. A text that starts with `/` and names a command an extension registered
   runs that command, with the text after the first space as its arguments.
   [`/mcp`](mcp.md#the-mcp-command) is such a command while MCP is on. No run
   starts and the model is not asked.
2. Otherwise the extensions' `input` hooks see the text. One may change it,
   or handle it (`InputHandled`): then no run starts, as for a command.
3. In the text the hooks left, `/skill:<name> [args]` becomes the skill
   block and `/<name> [args]` the expanded prompt template or custom
   command of that name, also a template named like a built-in command of
   the interactive session (`/model`, `/tree`, ...).
4. Every other text is the prompt as it stands. That includes the built-in
   commands of the interactive session (`/model`, `/compact`, `/exit` and
   the rest), an unknown `/name` and a line that starts with `!`: the model
   receives them as text.

The text is not trimmed: ` /mcp` with a leading space is a prompt.

Input queued while a run is in flight follows the same rules, as in Pi:

- `steer` and `follow_up` whose text names an extension command (also
  `/mcp`, and also while the session is idle) fail with
  `Extension command "/<name>" cannot be queued. Use prompt() or execute the command when not streaming.`
- A `prompt` that names an extension command runs it at once, while the run
  goes on, and is answered `handled` when the command returned; a failure
  is an [`extension_error`](#extension-errors) before that response.
- Otherwise the `input` hooks see the text when the message is queued, as
  in Pi's `_queueUserInput`: a hook that handles it ends it (the response's
  `data.disposition` is `"handled"` and nothing is queued), and in the text
  the hooks left a skill command or prompt template is expanded, so
  `queue_update` and the run see the expanded text. The hooks do not see
  the message again when it runs. The response is written once the hooks
  have returned; while they run (a dialog of theirs gets its answer) later
  commands are read and handled, and queued messages keep their order.

What a handled prompt (case 1, or a hook that handled it) looks like:

| Mode | Result |
| --- | --- |
| `--print` | Nothing on stdout, exit status 0. |
| `--mode json` | The session header line and no event, also no `agent_settled`. |
| `--mode rpc` | The `prompt` response has `data.disposition` `"handled"` and is written when the command has returned. No event follows, so a client must not wait for `agent_settled`. |

The other dispositions of an RPC `prompt`: `"started"` is written just
before the run's `agent_start`, `"queued"` at once for a prompt that went
behind the run in flight.

Print and JSON mode have no UI, as in Pi: a notice (`ctx.ui.notify`, the
status `/mcp` prints, the notices of MCP servers) is dropped, so
`pipy -p /mcp` shows nothing. In RPC mode notices are
[`notify` requests](#extension-ui-requestresponse-channel) to the client,
written before the response. A command that raises is an extension error,
and its prompt is handled all the same: in print and JSON mode the line
`Extension error (command:<name>): <message>` on stderr, in RPC mode an
[`extension_error` object](#extension-errors) written before the response.
A line typed into a session keeps pipy's report
`pipy: extension command /<name> failed (<error type>)`.

Different from Pi:

- A skill that is unknown or cannot be read, and a template that expands to
  nothing, say so on stderr; the text then goes to the model unchanged.
  Custom commands (`.pipy/commands`) expand like templates.

The interactive session is not affected: a line typed into the terminal UI
or the plain REPL, also one piped to `pipy` without `--print`, runs the
built-in commands as before. A [product session](sdk.md)'s `submit()`
handles its text like a prompt, as Pi's SDK `session.prompt()` does.

## (c) `--print/-p` One-Shot Mapping

`pipy ... -p "<prompt>"` / `--print` runs one non-interactive turn and prints
**only the final assistant text** to stdout, then exits, mirroring
`runPrintMode(..., { mode: "text" })`. Mapping rules from Pi (`args.ts`,
`main.ts`):

- `-p`/`--print` selects text one-shot mode. An immediately following bare
  argument that is not a flag/`@file` is consumed as the prompt.
- The low-level automation resolver mirrors Pi's `resolveAppMode(...)`, where
  non-TTY stdin can select text one-shot mode. The product `pipy` CLI
  deliberately overrides that part: bare piped stdin stays interactive REPL
  input, so callers select one-shot behavior explicitly with `--print`/`-p`.
  `--print` reads stdin only when no positional prompt is provided.
- On a failed/aborted final assistant message, text mode prints the error to
  stderr and exits non-zero; otherwise it prints each assistant text content
  block to stdout and exits 0.
- `@file` args and trailing positional messages are sent as prompts in order,
  exactly as in interactive/print parsing.

Pipy's existing `pipy run` text behavior (final native provider text to stdout
on success, diagnostics to stderr) is the same semantic contract and is the
natural home for `-p`/`--print`; the spec does not require a new subcommand name
if `pipy run` grows the `--print` and `--mode` flags instead.

## (d) Relationship to / Replacement of `--native-output json` (done)

The former `--native-output json` (pipy-only) emitted one final metadata object:
`schema: "pipy.native_output"`, `run_id`, `status`, `exit_code`, record paths,
and a `capture` block asserting `prompt_stored: false`, `model_output_stored:
false`, `tool_payloads_stored: false`. It was a **metadata-only divergence**
with no Pi analogue and not a JSONL event stream.

It has been **removed** and replaced by `--mode json`:

- `--mode json` is the Pi-compatible full-event JSONL stream (full message
  content, tool calls/results), not a single metadata object.
- `--native-output json` is now rejected with a migration message pointing at
  `--mode json` (and, for the metadata-recording one-shot path,
  `pipy run --agent pipy-native`). There is no deprecation alias.
- The metadata-only summary remains valuable for the `pipy-session` workflow
  archive/catalog surface, but it was never an automation event stream.

Archive privacy is unchanged for the `pipy-session` workflow archive/catalog:
the metadata-only recorder still stores no prompts, model text, tool payloads,
file contents, or diffs. The immutable native product session tree remains the
separate full-content durable store. The **only** thing that changes is that the
JSON/RPC *transport* is also a full-content surface; its payloads never cross
into the metadata-only archive.

### Recoverable request-preparation refusal

The native preparation boundary can refuse an accepted run without calling the
provider. It retains accepted user events, previous tools and usage, then emits
the existing `turn_end` and `agent_end` envelopes. The refused iteration emits no
assistant `message_start` or `message_end`; `turn_end.message` remains the
required empty assistant value (`role: assistant`, `content: []`). No provider
failure or cancellation is fabricated. Ordinary queue settlement still delivers
pending input and permits the next prompt in the same RPC lifetime.

Print mode reports `request_preparation_refused` and uses the existing failure
exit path instead of printing a stale answer from an earlier iteration. A current
refusal takes precedence over a retained older provider failure. JSON/RPC event
shapes and aggregate lifetime exit semantics are unchanged. Full failure details
remain private canonical product events/SDK state; bounded archive metadata
contains only that fixed classification. Live model-aware admission now uses this
path for invalid budget policy or estimated final overflow. It uses the real coding
settings, including optional `compaction.contextWindow`; the RPC compaction and
retry controls now route to those native settings and operation owners. The
existing [compaction](compaction.md) durable-origin and recovery boundaries apply.
There is no new RPC event envelope or queue owner. RPC retry controls use the
configured product policy described below.

The selected [D4a retry contract](harness-spec.md#bounded-request-retry-contract-d4a)
now applies configured retry policy to every provider's eligible ordinary
requests (Pi's classifier, DF1-F4). RPC observes the existing retry lifecycle envelopes within the same
accepted prompt. Failed attempts complete their own `message_end(error)`,
`turn_end` and `agent_end(willRetry=true)` without repeating earlier tools or
accepted user/system messages. The retry event counters describe reissues and exclude
the initial attempt and transport fallback. The D5d implementation connects
`set_auto_retry` to the effective product setting and `abort_retry` to the exact
active ordinary retry phase. The controls do not own a separate retry state or
event stream; the selected contract above defines their ordering and privacy
boundaries.

## (e) Python SDK Relationship

`src/pipy_harness/sdk.py` is the **in-process Python** product-session embedding
surface — Pi's TypeScript SDK equivalent. D6c11 removes its obsolete one-shot
compatibility helpers while preserving the separate `pipy run` runtime.
`--mode rpc` is the **out-of-process** embedding surface — Pi's `RpcClient`
equivalent. They are complementary:

- The SDK is for Python callers that link pipy directly (tests, smoke checks,
  library integrations). Product sessions return immutable native snapshots
  across repeated submissions with no implicit workflow record.
- `--mode rpc` is for non-Python or process-isolated callers that want Pi's
  exact JSONL protocol, asynchronous events, and mid-turn control.
- Both reuse the **same** native runtime (`PipyNativeAdapter`,
  `CodingSession`, `ProviderPort`, the native session tree). The RPC
  loop is a thin JSONL transport + dispatch layer over the same session object
  the SDK and CLI already drive; it must not fork the runtime.
- The provider streaming hook is the in-process analogue of
  `message_update`/`text_delta` events; the RPC/JSON emitter can be built on the
  same event source the sink observes.
- A future pipy `RpcClient`-style Python helper (spawn `pipy --mode rpc`, send
  commands, await correlated responses, subscribe to events) is optional and may
  live next to the SDK; it is not required for the conformance gate.

`docs/harness-spec.md` Deferred Work currently says "Network/wire-protocol RPC
daemon … remains deferred." This spec keeps the **network/socket daemon**
deferred but promotes the **stdin/stdout JSONL RPC mode** (and the full-event
JSON stream) to a planned parity track, because Pi's `--mode rpc` is a
stdin/stdout protocol, not a network daemon.

## Invariants

These hold throughout the track, not as later deferrals:

- **pipy-owned Python boundaries.** This is a Python design that reuses the
  existing native runtime, `ProviderPort`/`ProviderResult`/`ProviderRequest`,
  the native tool loop, and the native session tree. It is not a TypeScript
  port; command/event **names and field names** match Pi for client
  compatibility, but the implementation is pipy's.
- **stdlib only, no new runtime dependencies.** JSON over stdin/stdout via the
  standard library `json` module and a hand-written LF-only JSONL reader/writer.
  No pydantic, jsonschema, attrs. **Analyze asyncio:** Pi's RPC loop is
  promise/event-driven, but pipy must not add anyio/trio/uvloop and should avoid
  taking an asyncio framework dependency it does not already use. The viable
  stdlib designs are (1) a blocking reader thread feeding a dispatcher with a
  single writer thread applying backpressure via blocking flushed writes, or
  (2) the stdlib `asyncio` event loop (stdlib, no third-party dep) if the native
  runtime is already structured around it. The reader must stay responsive to
  `steer`/`abort`/`extension_ui_response` while a `prompt` run streams events;
  the chosen concurrency model must guarantee that and must serialize all stdout
  writes through one writer so records never interleave.
- **Full-content automation surface.** `--mode json` and `--mode rpc` emit full
  session events — assistant message content, tool-call arguments, tool results,
  bash output, compaction summaries. The metadata-first archive privacy posture
  does **not** apply here. The only hard redaction is auth secrets/tokens: API
  keys, OAuth tokens, and credential material are never emitted in events,
  responses, error strings, or state.
- **Archive privacy unchanged elsewhere.** There is no transcript sidecar: the
  former opt-in sidecar path was removed. The immutable native product session
  tree is the full-content durable store, while the `pipy-session` workflow
  archive/catalog remains metadata-only. Running in JSON/RPC mode does not
  cause prompts, model text, tool payloads, or any other live transport content
  to cross into that archive.
- **Strict LF-only JSONL framing** on both directions, one JSON object per line,
  single serialized writer, stdout backpressure honored.
- **Exact command/response vocabulary.** All 31 Pi RPC command types (including
  both `get_messages`/`get_commands` and the read-only `get_entries`/`get_tree`)
  plus the `extension_ui_response`
  control line (which is not itself a command) are accepted; unknown commands and parse failures
  produce well-formed error responses, never crashes. Unimplemented features
  return errors, not silent success.
- **`.git` default-deny and existing safety posture** for the `bash` tool and
  file tools are preserved exactly; RPC `bash` uses the same sandbox/allowlist
  as the tool loop.
- **Composes with, does not fork, the runtime.** The same native session object
  backs CLI, SDK, JSON mode, and RPC mode. Session switching/fork/clone/new
  rebind the event subscription and extension-UI context.
- Each slice ships focused tests, a green `just check`, updated docs, a
  conventional commit, and stops for review.

## Implementation Milestones (reviewed slices)

1. **Docs only.** This spec, plus links from `docs/pi-parity.md`,
   `docs/backlog.md`, and `docs/harness-spec.md`. No runtime behavior.
2. **JSONL transport core.** A stdlib LF-only JSONL reader/writer with the
   trailing-`\r` tolerance and Unicode-separator preservation, a single
   serialized writer with backpressure, and parse-error → error-response
   handling. Focused tests pin framing, multi-record buffering, and partial
   lines.
3. **Event serialization layer.** Map pipy's native session/tool-loop/provider
   events onto the Pi `AgentSessionEvent` JSON vocabulary (names + fields),
   including `assistantMessageEvent` deltas pipy already produces. Pin the
   serialized shapes against a fixture for the fake provider.
4. **`--mode json` one-shot.** Wire mode resolution (`--mode`, `--print`/`-p`,
   non-TTY default) and emit header + full event stream for a one-shot run with
   the fake provider. Replace the metadata-only path (the former
   `--native-output json` is now removed, not aliased).
5. **RPC dispatch loop — synchronous commands.** Read commands, dispatch
   `get_state`, `get_messages`, `get_session_stats`, `get_last_assistant_text`,
   `get_commands`, `set_session_name`, model/thinking/queue-mode commands;
   correlate responses by `id`; emit unknown/parse errors. No async prompt yet.
6. **RPC async prompt + mid-turn control.** `prompt` (async preflight success),
   streaming session events, `steer`, `follow_up`, `abort`, `queue_update`
   emission, steering/follow-up modes.
7. **RPC bash + compaction + retry.** `bash`/`abort_bash` over the real
   sandbox, `compact`/`set_auto_compaction` with `compaction_*` events,
   `set_auto_retry`/`abort_retry` with `auto_retry_*` events.
8. **RPC session ops.** `new_session`, `switch_session`, `fork`, `clone`,
   `get_fork_messages` over the native session tree, with event-subscription
   rebind. (Depends on `docs/session-tree.md` landing.)
9. **RPC extension-UI channel.** `extension_ui_request` emission and
   `extension_ui_response` handling with timeout defaults; degrade
   TUI-only capabilities deterministically. (Depends on `docs/extension-api.md`
   UI surface.) Built in part: `notify`, and `select` and `input` for
   `/mcp`; see the channel's section for what is missing.
10. **Lifecycle + shutdown hardening.** stdin EOF, SIGTERM/SIGHUP, extension
    shutdown, detached-child cleanup, stdout flush ordering.
11. **Retire `--native-output json` (done).** The flag was removed and is now
    rejected with guidance pointing at `--mode json`; `docs/harness-spec.md`,
    `docs/backlog.md`, `docs/parity-criterion.md`, and `README.md` were updated.

## Verification Plan

### Deterministic conformance gate (source of truth)

```sh
uv run python scripts/parity_checks/automation_rpc_conformance.py --json
```

The script drives pipy in RPC mode with the deterministic fake provider in a
temporary workspace and fails unless the protocol and event sequence are
correct. It must verify:

1. The process starts in `--mode rpc`, emits no stray stdout before the first
   command, and reads strict LF-only JSONL on stdin.
2. Sending `{"id":"r1","type":"prompt","message":"ROOT"}` produces, in order on
   stdout: a correlated `{"type":"response","id":"r1","command":"prompt","success":true}`
   (after preflight) and the full event sequence `agent_start`, `turn_start`,
   `message_start`, one or more `message_update` with `text_delta`,
   `message_end`, `turn_end`, `agent_end` (with `willRetry:false`).
3. The fake provider's deterministic assistant text appears in the
   `message_end`/`turn_end` payloads (full-content surface), and the streamed
   `text_delta` deltas concatenate to that final text.
4. `{"id":"r2","type":"get_state"}` returns a correlated success response whose
   `data` is a well-formed `RpcSessionState` (model, thinkingLevel, isStreaming,
   steeringMode, followUpMode, sessionId, messageCount, …).
5. `{"id":"r3","type":"get_messages"}` returns the recorded conversation
   messages with full content.
6. `{"id":"r4","type":"bash","command":"echo hi"}` returns a `BashResult` with
   `output` containing `hi`, `exitCode:0`, `cancelled:false`.
7. A mid-turn `steer` during a long fake prompt emits a `queue_update` event
   reflecting the pending steering queue, and `abort` terminates the run with a
   correlated success response and a final `agent_end`.
8. `set_session_name` then `get_state` shows the new `sessionName`;
   `get_session_stats` returns coherent counters.
9. An unknown command (`{"type":"frobnicate"}`) returns
   `{"type":"response","command":"frobnicate","success":false,"error":"Unknown command: frobnicate"}`,
   and a malformed stdin line returns a `command:"parse"` error response —
   neither crashes the process.
10. No API key, OAuth token, or credential material appears anywhere in stdout
    (events, responses, or error strings).
11. Stdin EOF triggers a clean shutdown with a zero exit code and a flushed
    stdout.
12. `--mode json "<prompt>"` (one-shot) emits the native session header line
    first, then the full event sequence, then exits 0; the removed metadata-only
    `pipy.native_output` schema is **not** emitted.
13. `--mode json "TOOLCALL"` makes the fake provider ask for one `bash` call
    (`echo hi`): `tool_execution_update.partialResult` and
    `tool_execution_end.result` are `{content, details}` objects with typed
    content blocks, and `tool_execution_end` carries an integer `durationMs`.

`--json` prints a machine-readable pass/fail summary per check, mirroring the
existing `scripts/parity_checks/*.py` style (e.g. `branching_behavior.py`),
exits 0 when all checks pass and 1 otherwise, and makes no real network/AI
calls.

### Focused tests

- JSONL reader: multi-record buffering, partial trailing line, trailing `\r`,
  U+2028/U+2029 preserved inside strings, split only on `\n`.
- Single-writer backpressure: lines never interleave under a slow consumer.
- Event serialization: each `AgentSessionEvent`/`AgentEvent` type maps to the
  correct `type` discriminator and field set for the fake provider; deltas
  concatenate to the final text.
- Response correlation: every command echoes its `id`; commands without `id`
  still get a response; `success:false` carries an `error` string.
- Async `prompt`: success response is emitted only after preflight; events
  stream before the next command is processed; `steer`/`follow_up`/`abort` are
  accepted mid-turn and emit `queue_update`.
- Mode resolution: `--mode rpc`, `--mode json`, and `--print`/`-p` each select
  the correct mode; bare non-TTY stdin remains interactive unless a headless
  mode is explicit.
- Session ops rebind: after `switch_session`/`fork`/`clone`/`new_session`,
  events come from the new active session; an extension cancel yields
  `{cancelled:true}` and no rebind.
- Extension-UI channel: `extension_ui_request` is emitted and a matching
  `extension_ui_response` resolves it (`tests/test_native_automation_rpc_ui.py`).
  The `timeout` fallback is not built.
- Secret hygiene: no provider keys/tokens reach any stdout object.
- Retirement: `--native-output json` is rejected with guidance (the flag was
  removed); `--mode json` is the supported full-event path.

Suggested test files: `tests/test_native_automation_jsonl.py`,
`tests/test_native_automation_json_mode.py`,
`tests/test_native_automation_rpc_dispatch.py`,
`tests/test_native_automation_rpc_prompt.py`.

### Pi comparison harness

`scripts/parity_checks/automation_pi_comparison.py --json` is the deterministic
Pi-vs-pipy comparison. It runs the **same** headless workflow in the local Pi
reference and in pipy with deterministic offline providers on both sides, then
normalizes volatile fields (ids, timestamps, cwd temp paths, token counts) and
the streaming-delta granularity and asserts the two agree on:

- the normalized session-event order and type discriminators (role-tagged
  agent/turn/message lifecycle), treating the assistant streaming-delta run as
  one group — pipy emits the `text_delta` subset its provider produces while Pi
  also frames `text_start`/`text_end`, a documented, allowed divergence;
- the assistant's final text and the concatenation of its streamed deltas;
- `agent_end` semantics (`willRetry` and the run's message roles, which start
  with the leading system message);
- the leading system message's shape: empty `content`, `sections` starting
  with `preamble` and ending with the tagged `cwd`, every other section
  wrapped in its tag, and `toolsAdded` declarations. The prompt text and tool
  set differ by design;
- the key sets of the assistant `usage` object and its `cost`, on the streamed
  partial and on `message_end` (USAGE1);
- durable session-tree reconstruction on the pipy side (the native session tree
  rebuilds the same system+user+assistant transcript the event stream
  describes).

The Pi side is driven through Pi's real `AgentSession` with the faux `streamFn`
via `scripts/parity_checks/pi_faux_event_driver.mts`, run from source with
`node` and pi-mono's source resolver as pi-mono runs its own TypeScript (Node
22.19 or later), so it is offline and deterministic. Set `PI_MONO_DIR` to the
checkout (default `/Users/jochen/src/pi-mono`). When the Pi checkout, deps or
node are unavailable, the harness reports `passed: false` with the reason and
exits 2; it never reads as passing. Exact byte-for-byte JSON matching with Pi
is **not** the gate; structural/semantic equivalence is, and the deterministic
pipy conformance via `automation_rpc_conformance.py --json` is the hard gate.

System messages (SYS1a, Pi `9e05370b2`): the first run of a session opens
with `message_start`/`message_end` for a `role: "system"` message right after
`turn_start`, and `agent_end.messages` starts with it. See
[System messages](#system-messages). The comparison passes against Pi
`4df157433`.

Before treating the track as complete, run:

```sh
uv run python scripts/parity_checks/automation_rpc_conformance.py --json
PI_MONO_DIR=/Users/jochen/src/pi-mono \
  uv run python scripts/parity_checks/automation_pi_comparison.py --json
uv run pytest tests/test_native_automation_*.py
just check
just parity-score
```

Update `docs/harness-spec.md`, `docs/backlog.md`, `docs/parity-criterion.md`,
`docs/pi-parity.md`, `README.md`, and this spec to match shipped behavior, and
get an independent review pass for each transport/protocol slice.

### F4b attempt visibility and logical settlement

Ordinary retry visibility is per low-level agent run; accepted prompt ownership
continues across all attempts. The internal canonical AgentRunSettled has no wire
envelope. NativeRpcServer publishes `willRetry=true` endings without consuming the
attached _NativeSessionControlBridge claim. It buffers at most one terminal
`willRetry=false` envelope and publishes it atomically with logical claim
settlement, before successor start. Thus get_state after a terminal agent_end
already observes settlement. Backoff cancellation instead emits auto_retry_end
with Retry cancelled and no fresh aborted message/start/end, but logical settlement
still retires the claim, reserves/wakes any successor and reaches agent_settled at
true idle. Active-attempt abort retains its stopped partial. SDK cumulative results
are separate from per-attempt `agent_end.messages`; private summaries and manual
compaction claims retain their distinct existing owners.

The final extension agent_end hook runs before terminal wire publication and
logical claim settlement. While that hook runs, get_state.isStreaming remains
true and an accepted queued successor stays pending. Its return permits atomic
terminal envelope/claim publication, then queue_update and successor start.
Intermediate willRetry=true attempt envelopes are immediate and precede their
extension hooks. This deliberate distinction follows final logical ownership;
agent_settled remains the later true-idle notification.

### Private summarization retry statuses

JSON/RPC CodingSession compositions emit summarization_retry_scheduled,
summarization_retry_attempt_start and summarization_retry_finished directly as
session statuses. All carry source (compaction or branchSummary), attempt and
maxAttempts (reissues excluding the initial call, each bounded by nine). Scheduled
adds delayMs (0..120000) and fixed errorMessage "Summarization failed"; finished
adds outcome (succeeded, failed, cancelled or stale), with that same fixed
errorMessage only for failure. No raw
error, summary, text, thinking, tools, usage or request data appears. These fields
are pipy's bounded privacy projection of Pi's dedicated event names; source and
outcome are intentional extensions and Pi's raw failure text is suppressed.

A finished record closes provider retry execution, not summary acceptance or
persistence. Later staleness cannot produce a second finish or rewrite success.
No retry means no invented sequence statuses. Canonical ProductSession AgentEvent
SDK subscriptions, assistant transcripts, extension lifecycle hooks and workflow
archives receive none. Every provider captures the configured policy once with
zero jitter; frozen requests/handles and summary witness guards remain owned by
the existing operation. Generic abort cancels auxiliary work; abort_retry remains
a successful no-op there. Existing accepted manual compact result projection is
unchanged and can still return the accepted summary.
