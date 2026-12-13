# JSON Mode

`pipy repl --mode json "<prompt>"` runs one non-interactive pipy session and
writes a Pi-style full event stream as newline-delimited JSON. Use it when a
script wants the same runtime as the interactive product but needs structured
stdout instead of terminal UI text.

```sh
uv run pipy repl --mode json "Summarize this repository"
```

By default since DE44h (`PIPY_DURABLE_DEFAULT` unset or `1`), and for an
existing durable store under every value, `--mode json` runs on the durable
product (DE44d); `PIPY_DURABLE_DEFAULT=0` keeps the legacy executor for new
sessions (the rollback). The durable route writes the same
header line, the committed events once the submission settles (no streamed
`message_update` deltas) and one `agent_settled`. See
[ordinary print and JSON on the durable product](durable-headless.md#ordinary-print-and-json-under-the-durable-policy-de44d).

## Stream format

- stdout contains only LF-delimited JSON objects. Split on `\n`; payload strings
  may contain escaped newlines.
- stderr carries diagnostics, warnings, and provider/setup errors that are not
  session events. As in Pi, no startup chrome, prompt echo or footer is
  written there; a successful run leaves stderr empty (also for `--print`
  and `--mode rpc`).
- The first stdout object is the native session header:

  ```json
  {"type":"session","version":1,"id":"...","timestamp":"...","cwd":"..."}
  ```

- Later objects are session events from the real native tool loop: agent and turn
  lifecycle, message start/update/end, tool calls and results, queue updates,
  compaction/retry events, and related session events.

A prompt that names an extension command, such as `/mcp`, runs the command
and starts no run: the header is then the only line. JSON mode has no UI, so
the command's notices are dropped, as in Pi; a command that raises is the
line `Extension error (command:<name>): <message>` on stderr. Other texts that start with `/`, the built-in commands
of the interactive session included, go to the model. See
[Commands in a prompt](automation-rpc.md#commands-in-a-prompt).

The detailed event vocabulary and conformance contract live in
[Automation & RPC](automation-rpc.md). This page is the user-facing quick
reference.

## Reading the stream

A shell pipeline can process one object per line:

```sh
uv run pipy repl --mode json "List the main docs" |
  python3 -c 'import json,sys; [print(json.loads(line)["type"]) for line in sys.stdin]'
```

For one-shot automation that only needs final assistant text, prefer
`uv run pipy repl --print "<prompt>"` instead of filtering the JSON event stream.
For long-lived bidirectional control, use [RPC Mode](rpc.md).

## Content and privacy

JSON mode is a full-content automation surface. Event payloads can include user
messages, assistant text, tool-call arguments, tool results, and bash output.
Do not pipe it to logs unless that destination is allowed to hold transcript and
tool-output content. Auth secrets and credential tokens should still never be
emitted.

This differs from the separate `pipy-session` metadata/catalog utility, which is
summary-safe by default.
