# RPC Mode

`pipy repl --mode rpc` starts a long-lived Pi-style automation process. The
process reads JSONL requests on stdin, writes JSONL responses on stdout, and also
emits asynchronous session events while agent turns run.

```sh
uv run pipy repl --mode rpc
```

Use RPC mode when a controller needs process isolation plus mid-session control:
prompting, aborting, queueing follow-up input, inspecting state, running bash,
or naming the current session without driving the terminal UI.

Since DE44h `--mode rpc` serves its framing over a durable SQLite store by
default (`PIPY_DURABLE_DEFAULT` unset or `1`, and for a session that is
already a durable store under every value; DE44e): a new session is a store,
`--no-session` runs in memory, and `-c` or `--session <id>` reopens and
resumes a killed run once. See
[ordinary `--mode rpc` under the durable policy](durable-rpc.md#ordinary-mode-rpc-under-the-durable-policy-de44e)
for the differences. `PIPY_DURABLE_DEFAULT=0 pipy --mode rpc` starts new
sessions on the legacy server this page describes (the rollback); `pipy
durable rpc` serves the same framing over a store at an explicit path
([durable JSON/RPC](durable-rpc.md)).

## Framing

- stdin and stdout are LF-delimited JSON objects.
- Requests may carry an `id`; known-command responses repeat it. Unknown-command
  errors omit the input `id`.
- stdout may also contain asynchronous session events that are not direct
  responses to a request.
- stdout also carries `extension_ui_request` objects: notices, and questions
  the client has to answer; and `extension_error` objects, which report an
  extension command that failed.
- stderr is for diagnostics that are not protocol messages; startup chrome and
  the footer are not written there.

The exact command and event contract is maintained in
[Automation & RPC](automation-rpc.md); this page is the user-facing overview.

## Command families

The shipped protocol implements:

- prompting and asynchronous prompt execution. The `prompt` response says
  what became of the prompt in `data.disposition`: `started`, `queued`, or
  `handled` for a prompt that ran an extension command such as `/mcp` and
  started no run (see
  [Commands in a prompt](automation-rpc.md#commands-in-a-prompt));
- steering/follow-up queue control and abort;
- live model/thinking controls and reported queue-mode settings;
- message/state introspection and message/tool counters;
- current-session naming;
- bash execution with bounded terminal output and zero or more asynchronous,
  correlated `bash_execution_update` records through `command_sandbox.run_command`
  and its direct-command policy, separate from the model's `BashTool` policy.
  Their optional `id` mirrors the original request ID; `delta` is append-only
  and line-gated/redacted before nonblocking relay admission. A separate
  emitter performs the blocking JSONL write, so direct process cleanup stays
  reachable under stdout backpressure. See
  [Automation & RPC](automation-rpc.md#d7b-incremental-direct-bash-output-contract).

Recognized command names do not imply implemented behavior:

- `compact` is an idle-only worker operation over the native semantic-compaction
  owner. It emits a paired compaction lifecycle and then its correlated result;
  `abort` cancels its claimed summary work. `set_auto_compaction` changes the
  actual effective compaction setting. `set_auto_retry` changes effective
  `retry.enabled` through the settings owner; it accepts only a JSON boolean and
  refuses a conflicting CLI or environment override. `abort_retry` cancels only
  an exact active ordinary retry phase and otherwise succeeds as a no-op; see the
  [D5d adoption contract](sdk.md#d5d-rpc-retry-control-adoption-contract).
- `new_session`, strict `switch_session`, exact-entry `fork`, and current-leaf
  `clone` are native idle-only transition operations. They retain one RPC
  lifetime and rebind its session projections after publication; terminal
  command adoption remains deferred. `export_html` returns a correlated
  not-yet-implemented error.
- Steering and follow-up delivery remains one message per turn boundary, steering
  first, regardless of the reported queue mode.
- Model and thinking controls are idle-only owner operations. Available models
  are locally available, tool-capable catalog rows plus the active custom
  selection. Model switches rebuild the next provider request and reset coding
  history/usage; thinking-only refreshes retain them. `enabledModels` scopes
  model cycling when effective, and model/thinking no-ops emit no event. An
  injected provider remains a static singleton with `off` thinking.
- `get_commands` lists the extension commands, prompt templates and skills a
  `prompt` can run. `get_session_stats` counts
  messages and tool calls/results and reports the live session's Pi-shaped
  `tokens` (uncached `input`, `output`, `cacheRead`, `cacheWrite`, `total`) and
  catalog-priced `cost`. Those totals restart at a model switch and are not
  restored for a resumed session (Pi sums persisted per-message usage).
- The extension-UI channel is built in part. Notices arrive as
  `extension_ui_request` objects with `method: "notify"`. `/mcp` asks the
  client to choose a server with a `select` request and for the pasted
  redirect URL of a sign-in with an `input` request; the client answers
  each with an `extension_ui_response` line of the same `id`, and the
  session waits until it does. An extension's own dialogs and the other
  request methods are not sent. See
  [the channel](automation-rpc.md#extension-ui-requestresponse-channel).
- Direct RPC `bash` has a fresh private cancellation event per accepted
  operation. `abort_bash` snapshots and cancels every active operation and
  succeeds when idle. Explicit abort terminates the direct child process group
  and returns `cancelled: true, exitCode: null`; sandbox timeout uses the same
  cleanup but returns `cancelled: false, exitCode: null`.

See [Automation & RPC](automation-rpc.md) for exact response and event contracts.

## Minimal client shape

A controller writes one JSON object per line and reads both responses and async
events:

```python
import json
import subprocess

proc = subprocess.Popen(
    ["uv", "run", "pipy", "repl", "--mode", "rpc"],
    stdin=subprocess.PIPE,
    stdout=subprocess.PIPE,
    stderr=subprocess.PIPE,
    text=True,
)

# For a runnable state query, see docs/automation-rpc.md `get_state` and
# tests/test_native_automation_rpc.py. Real clients should send one documented
# request object per line, then keep reading because responses and async session
# events share stdout.
```

Use the protocol spec before depending on a specific command payload shape; this
page intentionally avoids duplicating the full RPC type table.

## Choosing JSON, RPC, print, or SDK

- Use [JSON Mode](json.md) for one prompt with a complete event stream.
- Use `--print`/`-p` for one prompt when only final assistant text is needed.
- Use RPC mode for a long-lived out-of-process controller.
- Use the [Python SDK](sdk.md) for persistent in-process product sessions.

## Content and privacy

RPC mode is a full-content automation transport. Protocol events and responses
can include user prompts, assistant text, tool-call arguments, tool results, and
bash output. Treat stdout as transcript data. This is separate from the
summary-safe `pipy-session` metadata/catalog utility.

## Active-run cancellation

`abort` reaches the active provider, semantic-summary or model-tool worker.
Model-driven tools use canonical cancellation and bounded cleanup; a completed
tool result and its effects remain recorded if completion wins the race.
Cancellation discards late success and suppresses new output after retirement,
but cannot undo effects or synchronously stop an uncooperative extension tool.
Idle abort remains harmless and the next accepted prompt can run normally.
`abort_retry` is narrower: it affects only an active ordinary provider retry
phase, including its backoff, reissue admission, and reissued provider work.
It settles that accepted run through the normal cancellation lifecycle while
preserving queued input. It cannot cancel a later run or private semantic and
branch-summary retries. Its response may arrive before or after the asynchronous
retry lifecycle event.
The separate RPC `bash` / `abort_bash` command retains the command sandbox's
restricted policy while owning one exact-operation cancellation event. An abort
cannot reach a result that has already fixed or a later successor. It returns
`cancelled: true, exitCode: null` only for an explicit abort; timeout returns
`cancelled: false, exitCode: null`.
Direct bash output updates are asynchronous JSONL records, never carry a new
operation identifier, and precede their operation's terminal response. The
terminal `BashResult.output` remains the authoritative bounded output; a slow
stdout consumer cannot hold up direct-bash timeout or abort cleanup.
