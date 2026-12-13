# Sessions

Pipy saves product conversations as durable sessions by default: one private
SQLite store per session that records every committed step, so a crashed or
killed run resumes where it stopped (see
[Durable sessions by default](#durable-sessions-by-default)). The legacy
Pi-style native session tree (an append-only JSONL file) stays available as the
rollback with `PIPY_DURABLE_DEFAULT=0`, and existing trees keep opening; the
rest of this page describes that tree where it says JSONL.

## Durable sessions by default

Since DE44h a new ordinary session (`pipy`, `pipy -p`, `--mode json`,
`--mode rpc`) is a durable session when `PIPY_DURABLE_DEFAULT` is not set: a
SQLite store in the same workspace bucket a JSONL tree would use, or an
in-memory session with `--no-session` (no session file; the provider's auth
store keeps its private request material, `<auth file>.request-material`, as
for every durable session). The SDK's `create_product_session` without an injected
`tree` creates an in-memory durable session (`tree=` keeps the legacy writer
under every value), and `open_product_session` opens a store and runs
an interrupted run at its next `submit`. An interactive durable session writes
no `pipy-session` workflow record; `--goal`, `--slug` and `--root` refuse
`workflow_record`. The variable
is read once per start; `1` means the same, `0` selects the legacy executor for
new sessions, and any other value refuses before a file is opened.

Start and reopen:

```bash
pipy                                  # new durable session in the editor
pipy -p "Summarize README.md"         # print mode, new store
pipy --mode json "List the tests"     # JSON events, new store
pipy --no-session -p "scratch"        # in memory, no session file
pipy -c                               # continue the latest session
pipy --session 3f2a                   # reopen by ID, prefix or path
pipy -r                               # pick from both kinds
```

```text
~/.local/state/pipy/native-sessions/--<encoded-cwd>--/<timestamp>_<id>.sqlite
```

A reopen follows the session's own binding under every value: a store reopens
durably, a JSONL tree with the legacy executor. A killed or crashed run is
resumed once by the next writer (`-c`, `--session` and RPC at the open, the
SDK at its next `submit`); one writer
holds a store at a time, a second start refuses `busy`.

Roll back (new sessions only; nothing is converted):

```bash
export PIPY_DURABLE_DEFAULT=0
pipy                                  # new JSONL session, legacy executor
pipy --session "$STORE_ID"            # an existing store still opens durably
```

When the latest session of a workspace is a JSONL tree, `pipy -c` under the
default refuses with a choice (nothing is written): open it deliberately with
`pipy --session <id>` (the legacy executor), migrate it into a store with
`pipy durable migrate stage`, `validate` and `activate --session <id>
--workspace .` ([migration](durable-legacy-migration.md); `reverse` exports
the store's writes back), or continue it under `PIPY_DURABLE_DEFAULT=0`.

What a durable session does not do yet is refused by name before any input
is admitted, provider called or tool run (`pipy: <capability> is not
supported by a durable ordinary session yet; <next action>`, exit code 2; a
start refuses before any session file, while a refusal at an existing
store's open, such as `json_events`, may keep the open's own recovery
repairs); a start's next action also names `PIPY_DURABLE_DEFAULT=0`. The
ones you may meet:

- no configured provider outside the interactive terminal (print, JSON, RPC,
  the SDK): pass `--native-provider`/`--native-model` or set
  `defaultProvider`/`defaultModel` (`provider`). The interactive terminal
  starts without a store instead; `/login` and `/model` choose a model and
  the first prompt creates the store. There is no offline fake model;
- in the editor, `/import` shows a notice (an import is a migration:
  `pipy durable migrate`), and `/reload` keeps the bound extensions and MCP
  servers (`/mcp` rebinds MCP servers); the other built-ins, `!` and `!!`
  lines run as in a legacy session;
- an extension tool with `prepare_loadout` beside both code mode and tools
  to load whose presenter changes `codemode`, or an SDK caller's own
  `reaches_tools` tool (`reaching_tools`); `before_agent_start` beside listed MCP servers or with a
  model that takes mid-conversation system messages, and
  `mcp_servers_change` beside the built-in MCP (`extension_hooks`);
- an SDK caller's live `ProviderPort` (`provider`; pass a
  `DurableProviderProfile`).

A custom extension message without a routing is dropped with a notice. The
complete list, with the owning work order of each, is the
[DE44h refusal table](specs/2026-12-09-durable-de44-slices.md#de44h-refusal-table).
Back up a store while no writer runs: copy the `.sqlite` file with any `-wal`
and `-shm` next to it and the activity marker
(`~/.local/state/pipy/native-writer-locks/activity/`); see
[selection](durable-session-selection.md#the-activity-marker).

## Where sessions live

Both kinds are stored outside the repository, in the same per-workspace
directory; a legacy native session tree (JSONL) is named:

```text
~/.local/state/pipy/native-sessions/--<encoded-cwd>--/<timestamp>_<id>.jsonl
```

Each working directory gets its own encoded subdirectory. The native session
file is the product transcript: it may contain user prompts, assistant text,
tool calls/results, bash output, model/thinking changes, names, branch
summaries, and compaction summaries.

This is separate from `pipy-session`, which remains a summary-safe
catalog/learning utility. Use native sessions for product resume and `/tree`;
use `pipy-session list/search/inspect` only for metadata-first workflow records.

## Thinking history and model changes

Native sessions retain the original ordered assistant content, including
thinking, provider signatures, and provider/API/model provenance. Resuming or
switching models does not rewrite those historical messages. Provider requests
include thinking only when all three provenance fields match the target;
foreign thinking is omitted, including readable, redacted and encrypted blocks.
Messages with missing API provenance are treated as foreign. Visible text and
paired tool calls/results still replay, without executing historical tools.
Native Mistral captures retain unsigned ordered thinking and canonical
`mistral-conversations` provenance independently of the `mistral` catalog route.
Exact-target replay sends native nonblank thinking text without forwarding opaque
signatures; older `api=null` or `api="mistral"` records are not provenance aliases.
See [provider replay behavior](providers.md#thinking-images-and-current-limits) for request details.

## Starting and opening sessions

A normal interactive run creates or continues a native session automatically:

```bash
pipy
pipy "start with this prompt"
```

Session startup flags mirror Pi's product workflow:

| Flag | Behavior |
| --- | --- |
| `-c`, `--continue` | Continue the most recent native session for this workspace; creates one if none exists. |
| `-r`, `--resume-session` | Open the resume picker in a TTY; outside a TTY, continue the most recent session. |
| `--session <path|id>` | Open a specific session file or partial session ID. |
| `--session-id <id>` | Open or create a session with an exact safe ID. |
| `--fork <path|id>` | Fork an existing session into a new native session file. |
| `--session-dir <dir>` | Use a custom native session store root for lookup and writes. |
| `--name <name>`, `-n <name>` | Set the session display name after open/create/fork. |
| `--no-session` | Run ephemerally: do not create a native session tree or metadata archive record. |
| `--verbose` | Force startup/resource chrome for this run, even when `quietStartup` is enabled. |
| `--offline` | Disable startup network operations for this run by setting pipy's offline/version-check guards. |

`--fork`, `--session-id`, `--session`, `-c`/`--continue`,
`-r`/`--resume-session`, and `--no-session` are mutually constrained like Pi; an
invalid combination exits with a CLI error instead of guessing.

If `--session <id>` resolves only to a different project, pipy reports that and
prompts in a TTY before forking it into the current project.

## In-session commands

| Command | Use |
| --- | --- |
| `/session` | Show the current session file, ID, branch/status details, usage, and counts. |
| `/name <name>` | Rename the current session. |
| `/new` | Start a fresh native session. |
| `/resume` | Pick or continue a previous native session. |
| `/tree` | Browse the session tree and continue from an earlier point. |
| `/fork` | Create a new session from an earlier message/session. |
| `/clone` | Duplicate the current active branch into a new session. |
| `/compact` | Reduce provider-visible context and append a durable compaction entry with the exact retained boundary. |
| `/export [file]` | Export the current session to HTML by default, or active-branch JSONL when `file` ends in `.jsonl`. |
| `/import <file>` | Import a native session JSONL file. |
| `/share` | Upload the session as a private GitHub gist when configured. |

## Branching model

A session file is a tree. Every entry has an ID and parent ID, so choosing an
earlier point creates a new branch without deleting old history.

Common workflows:

- Use `/tree` to jump to an earlier user message, edit or submit a new prompt,
  and continue from there.
- Use `/fork` when you want a new session file starting from a selected earlier
  point or another session.
- Use `/clone` when you want a new session file containing the current active
  branch.

When you resume a session, pipy rebuilds provider context from the active branch
only. Sibling branches stay in the file and remain available through `/tree` or
export, but they are not sent as active context unless selected.

## Compaction and long sessions

Long sessions can be compacted manually with `/compact` and automatically when
history grows. Compaction keeps recent turns verbatim, drops older provider
context from the next request, and records a durable `compaction` entry so
resume and `/tree` rebuild the same reduced active branch. See
[Compaction](compaction.md) for details and limitations.

## Daily-use evidence and current limits

The automated baseline uses a scripted provider with real production `read`,
`edit`, and `bash` tools in a temporary workspace. It fixes a tiny Python program,
runs its check, exits, and opens the durable JSONL in a fresh coding-session
object. Assertions verify the changed file, the check's zero exit status and
output, and exact ordered tool calls/results in the continuation request without
executing tools again. Run it with:

```sh
uv run pytest tests/test_native_daily_use_baseline.py
```

This proves deterministic product-path continuity through stream input. It does
not establish a separate-process restart, live provider/model configuration,
semantic-summary quality, or the experience of completing a real repository
task. Live-provider dogfooding remains unverified. Existing automated coverage is
separate for the following workflows; test references are under `tests/`.

| Workflow | Automated evidence | Current limit |
| --- | --- | --- |
| Edit/check/reopen | `test_native_daily_use_baseline.py::test_production_edit_check_and_durable_reopen_preserve_exact_context` | Scripted provider; no interruption or compaction in this scenario. |
| Interrupt/steer | `test_native_coding_session_terminal_pty.py::test_pty_active_turn_interrupt_cancels_and_returns_to_prompt` and `::test_pty_steering_and_follow_up_queue_and_drain_order` | Real PTY input with fake-provider cancellation and queue ordering; live-provider behavior unverified. |
| Provider failure | `test_coding_session_provider_failure.py::test_exhausted_transport_failure_leaves_repl_usable_for_next_prompt` | A new prompt succeeds after failure; there is no agent-wide automatic request retry. |
| Compaction | `test_native_coding_session_resume_compact.py::test_repeated_compaction_persists_each_cut_and_reopens_without_summary_groups` and `test_native_coding_session_tree.py` | Whole-group semantic-summary requests, cancellation, stale-result refusal, reopen after each cut, and destination-summary replacement are covered by synthetic providers, including `test_native_semantic_compaction.py`. Live semantic quality remains unverified. |
| Context replacement during a run | `test_native_coding_effects.py::test_retained_model_control_stops_stale_coding_run_publication` | A retained model control may replace the context; the stale run raises and closes the session lifetime before publishing stale history, tree entries, or usage. No live recovery is provided. |
| Extension load/close | `test_native_extension_conformance.py::test_golden_conformance_extension` exercises the existing conformance example, tool/command hooks and shutdown. | Separate from the persisted edit/check/reopen scenario. |
| Extension reload | `test_native_coding_session.py::test_successful_reload_publishes_one_coherent_generation_across_real_consumers` | Tests generation coherence across real consumers, not live-provider usability. |
| Headless control | `test_native_automation_rpc.py::test_prompt_emits_correlated_success_then_event_sequence` and `test_architecture_mode_contracts.py::test_json_mode_preserves_real_loop_order_with_mode_boundaries` | Protocol/event evidence; equivalent edit/check/resume through a supported public multi-turn Python API is not yet available. See [RPC](rpc.md) and [SDK](sdk.md) limits. |

Repeated cuts retain their durable boundary even after only one new user group.
Reopened coding context restores the summary separately from user groups. A
durable cut whose retained entry cannot be mapped is refused before live mutation;
an actual persistence failure after acceptance retains the existing state-first
failure behavior described in [Compaction](compaction.md).

`just test-pty-smoke` covers streaming, chrome, and project trust. The
interrupt/steer tests above live in the separate terminal PTY module.

## Export, import, and sharing

Session export/share surfaces operate on full product transcript data:

```bash
pipy --export ~/.local/state/pipy/native-sessions/--project--/session.jsonl out.html
```

Inside an interactive session, `/export` writes HTML to the default export path,
`/export <file>` writes HTML to that path, and `/export <file.jsonl>` writes the
active branch as JSONL.

Review exported HTML/JSONL before sharing. `pipy-session export` is a separate
metadata catalog export and is not the product session export path.
