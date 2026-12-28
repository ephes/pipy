# Pi Parity And Differences

Status: feature map with historical comparison snapshots. Current priorities,
reference commits and thread tasks live only in [integrated planning](backlog.md).

Pipy targets dependable Pi-class daily coding through its native Python runtime,
with selective feature coverage. Full Pi parity is not required. Pi remains the
reference for the behavior of selected interfaces; Python extension boundaries
and the implementation need not copy Pi's TypeScript layout.

The [historical parity inventory](parity-plan.md) and
[July gap audit](pi-mono-gap-audit.md) retain comparison evidence; their old
rankings and next-step language do not own current selection. Native product
sessions retain full content, while the optional metadata-only workflow archive
remains separate. Existing trust and credential hygiene still apply.

The older feature notes below are not a fresh parity measurement. Confirm a
selected task against source/tests and the integrated index before dispatch.

**Re-baseline (2026-09-29, Pi `4df157433`):** these slices realigned their
surfaces with Pi and updated the rows they touch; their deviations and
follow-ons are listed in [backlog.md](backlog.md).

- **MC1 / MC5:** model rows, provider defaults and thinking maps follow Pi's
  generated catalog; `just catalog-drift` reports drift
  ([provider-catalog.md](provider-catalog.md)).
- **CTX1:** context files and skills load the way Pi loads them (rows below).
- **PC1 / PC2:** OpenAI/Codex/Azure prompt-cache affinity and Anthropic/Bedrock
  `cache_control` with `PIPY_CACHE_RETENTION`
  ([providers.md](providers.md)).
- **UX1:** `/thinking` and its selector; the footer shows the live level.
- **COST1:** every model is priced from its catalog cost with Pi's
  `calculateCost`; the footer shows `$cost` and `(sub)`.
- **PR1 / PR2:** the `xai` and `github-copilot` providers.
- **SYS1a:** Pi's system messages (`9e05370b2`) are in the transcript: events,
  `agent_end.messages`, the session tree and the compaction checkpoint
  ([automation-rpc.md](automation-rpc.md#system-messages)).
  `automation_pi_comparison.py` passes.
- **SYS1b:** models whose compat accepts mid-conversation system messages
  receive them in place (OpenAI Responses/Azure/Codex developer messages with
  `additional_tools`/`tool_search` loads, Chat Completions and Mistral,
  Anthropic `system` messages with `tool_addition`/`tool_removal`); Google and
  Bedrock collapse as in Pi. The prompt is recorded as Pi's tagged sections
  (`preamble`, `addendum`, `project_context`, `skills`, `cwd`)
  ([provider-catalog.md](provider-catalog.md#mid-conversation-system-messages)).
- **Prompt sections and skills:** the default prompt is Pi's
  (`system-prompt.ts`, with `pipy` for `pi` and pipy's own docs in `docs`):
  `preamble`, `tools`, `rules`, `docs`, then the sections above, rebuilt for
  each run's active tools and pinned against Pi's output under Node
  (`tests/fixtures/pi_system_prompt_sections.json`). Skills run as
  `/skill:<name> [args]` with Pi's `<skill>` block and `[skill]` box;
  `disable-model-invocation`, the bash advertisement, directory naming and Pi's
  package-first / CLI-last order are ported. Remainder: backlog "Skills and
  prompt".
- **SYS1c:** the leading prompt has Pi's shape (Responses/Azure first input
  item, Chat Completions instruction role, Codex's empty-prompt default);
  sessions made before SYS1a send their state as a later message; `/tree`
  restores the branch's declared tools; Anthropic mid-conversation effort
  (`supportsMidConvoEffort`, `providerThinkingLevel`, `output_config` system
  messages, `block_binding`, betas). Remainder: backlog SYS1c.

**October updates (through main `e67e759b`, 2026-10-16):**

- **CM1:** optional [Python codemode](codemode.md) ships with a pinned WASI
  guest, nested tool calls, session-scoped `store`/`load`, and compact-output
  guidance. Python syntax and the synchronous native core are intentional
  differences from Pi.
- **MCP1:** [MCP](mcp.md) ships with stdio/streamable HTTP, `mcp.json`, OAuth,
  discovery/exposure, tool search, resources, `/mcp`, CLI management, reload,
  and extension/SDK hooks. The selected scope against Pi `a447ba11f` is complete;
  [acceptance evidence](acceptance/2026-10-13-mcp-parity.md) retains recorded
  differences and the outstanding authenticated live checks.
- **Daily-use repairs:** oversized auxiliary-summary recovery, stopped-turn
  persistence/rendering, ordinary and auxiliary retry visibility, footer context
  restoration, and compaction accounting landed. The backlog retains their
  detailed review outcomes and open boundaries.
- **Context elision:** the [evaluation](specs/2026-10-11-context-elision-evaluation.md)
  supports retaining current compaction; generic output elision is not enabled.

The feature table below is a historical inventory, not an exhaustive map of
October's extension, tool-result, MCP, and codemode behavior. Use the topic guides
and backlog for current contracts and gaps.

**Top-level CLI cleanup (2026-06-20):** the command surface is now Pi-shaped.
Bare `pipy` and `pipy "<prompt>"` launch the interactive product session (a bare
positional prompt seeds the first message); `auth|run|repl|config|install|...`
stay reachable as subcommands, with a bare subcommand-name token as a documented
reserved-word exception. The **no-tool REPL has been retired** — there is one
product REPL (the model-visible tool-loop session). Removed: `--repl-mode`,
`NativeNoToolReplSession`, the no-tool commands `/read` `/ask-file`
`/propose-file` `/apply-proposal` (and their archive-side events),
`--native-output json` (callers use `--mode json`), the `--archive-transcript`
sidecar (the native session tree is the transcript), the pipy-only `/template`
wrapper (prompt templates are invokable as their own `/<template-name>`
commands), and the pipy-only `/clear`, `/status`, `/help`, and `/theme` commands
— removed outright with no deprecation shims (Pi has none; the equivalents are
`/new`, `/session`, `/hotkeys`, and theme selection in `/settings`). Skills run
as Pi's `/skill:<name>` commands (pipy's `/skill <name>` is gone); pipy also
advertises discovered skills in the tool-loop system prompt (name + description
+ absolute location) when the `read` or `bash` tool is active and the model loads
a skill body on demand, and theme selection moved into the `/settings` dialog — both
earlier follow-ups are now done. Where rows below still describe the no-tool REPL
or these removed surfaces, read them as the pre-cleanup record; the cleanup note
here is authoritative.

## What Has Been Slopforked

Status labels are intentionally coarse:

- Implemented: the named capability exists for pipy's current architecture.
- Partial: pipy has a bounded subset of the Pi behavior.
- Narrow first slice: pipy has the first reviewed boundary, not the general Pi
  capability.
- Different foundation: pipy solves the same product need through a deliberately
  different storage or architecture model.
- Support path: implemented for capture/reference work, not the product
  runtime.

Project trust core now resolves for the final runtime cwd before project inputs
load. Closest-ancestor decisions live in owner-private `trust.json`; global-only
`defaultProjectTrust` and run-only `--approve`/`--no-approve` resolve the gate;
and untrusted runs retain global/explicit sources while excluding project
settings/resources/packages. Interactive startup can save current/parent or
session-only choices; `/trust`, guarded reload persistence, `/settings` default
control, package/config trust handling, and extension decision/read APIs ship.
This is an input gate, not a sandbox.

| Pi idea | Pipy state | Notes |
| --- | --- | --- |
| Local-first terminal coding agent | Partial | Bare `pipy` and `pipy "<prompt>"` start the interactive product session (the model-visible tool-loop REPL) in the current workspace; `pipy repl` is the same path. The tool-loop REPL enters a pipy-owned inline-scrollback TTY shell: finalized output commits into the terminal's normal buffer (so native scrollback in Ghostty/zellij reviews it) while the input and footer/status stay in a live frame pinned at the bottom, using the full window height. The captured-stream (non-TTY) fallback remains line-oriented. (There is one product REPL — the former no-tool REPL was retired in the 2026-06-20 cleanup.) |
| Direct provider access | Implemented (14 real providers plus fake) | `ProviderPort` now supports fake plus ds4, OpenAI Responses, OpenAI Chat Completions, OpenAI Codex subscription, OpenRouter, Anthropic, Google (Gemini Generative AI), Google Vertex, Mistral, Amazon Bedrock, Azure OpenAI Responses, Cloudflare Workers AI, xAI (on the Responses family), and GitHub Copilot (Anthropic Messages, Responses and Chat Completions per row, with `/login github-copilot`). Transports are standard-library-first and use no third-party provider SDKs; the Codex WebSocket transport uses the declared `websockets` dependency. See `docs/parity-criterion.md` for the locked historical feature list. |
| Arbitrary shell execution | Implemented | The model-visible `bash` tool is a real shell, matching Pi's bash tool: it spawns `bash -c <command>` in the workspace root with the inherited environment, an optional `timeout` in seconds (the whole process group is killed when it elapses), and returns the combined stdout/stderr to the model truncated like Pi's (TOOLS1): the last 2000 lines or 50 KB, with the full output saved to a `pipy-bash-<id>.log` temp file named in the `[Showing lines X-Y of N. Full output: <path>]` notice. Until READ2 `read` cannot open that file, so the model pages it with `bash`. Results follow Pi (TOOLS2): the output on success, and an error result ending in `Command exited with code N`, `Command timed out after N seconds` or `Command aborted` otherwise. The `!` shortcut keeps its output like Pi's `bash-executor.ts` (sanitized, last 2000 lines / 50 KB, full-output temp file) and records Pi's `bashExecutionToText` message text. Pipes, redirection, command substitution, globbing, chaining, and any executable on `PATH` are allowed. Registered in `production_tool_registry`. The archive boundary records only counters and labels — never the raw command string or output body. |
| Retry/backoff for transient provider errors | Implemented: Pi agent-level auto-retry for every provider (DF1-F4) | The canonical provider-turn executor retries any provider's failure that Pi's `isRetryableAssistantError` classifies as transient (overloaded, rate limit, 5xx, network, early stream end, ...), never quota/billing or context overflow, also after partial output, with `retry.baseDelayMs * 2^(n-1)` jitter-free backoff. The TUI shows the failed attempt's `Error:` line and Pi's `Retrying (n/m) in Ns... (escape to cancel)` loader; JSON/RPC emit `auto_retry_start` per retry and one `auto_retry_end` per sequence. Called directly, OpenAI-Codex keeps its own pre-first-event request-plus-stream retry. See [Retries](providers.md#retries). |
| Former unified-diff edit tool | Removed for Pi product parity | The pipy-only model-visible `edit_diff` tool and its implementation were removed outright in P2, without an alias or compatibility dispatch. `edit` is the sole edit tool and follows Pi's `edit.ts` (READ2b). |
| Automatic tool-output bounding | Implemented internally | `read`, `bash`, `grep`, `find` and `ls` bound their output with Pi's limits and notices (2000 lines / 50 KB, `limit=` hints; READ1, TOOLS1); provider-visible tool results and rendered result previews keep their own bounds. Pipy does not expose an agent tool that asks the model to resubmit already-seen output for shrinking. |
| Session export/import/share | Implemented | Native product sessions export through `/export` (full-tree self-contained HTML by default, active-branch linear JSONL for `.jsonl` paths), import through `/import <path.jsonl>`, share through `/share` as a secret GitHub gist, and non-interactively export with `pipy --export <session.jsonl> [output.html]`. `pipy-session export <stem>` remains a separate metadata-only catalog summary (export schema v2). The transcript sidecar and its `--include-transcript`/`--export-transcript` reader were **removed** in the 2026-06-20 cleanup; the native session tree is the transcript. |
| Session resume | Implemented (native session tree) | Product resume is the native session tree: `-c`/`--continue`, `-r`/`--resume-session` (interactive startup picker on a TTY, continue-most-recent on a non-TTY), `--session <path\|id>` (cross-project match prompts to fork), `--session-id <id>` (open-exact-or-create), and the in-session `/resume` picker overlay (search/scope/sort/named-only/rename/delete) all open/continue native product sessions with full conversation history. The old pipy-only metadata-only repl flags `--resume RECORD` / `--branch LABEL` (the `ResumeContext`/`compose_resume_system_block` seed) are **retired** as of 2026-06-09 — they competed with the product session tree. The separate `pipy-session resume-info <stem>` archive utility still exposes the metadata-only context (provider/model/turn labels, branch/compaction fields) as JSON for the catalog/learning surface; it never drives product resume. See [session-tree.md](session-tree.md). |
| Dynamic provider/model swap | Implemented in the product tool-loop REPL | The product-TUI interactive `/model` selector (and the direct `/model <provider>/<model>` form) switches the live provider/model through `NativeReplProviderState.select_model` — the shared provider-state boundary, not a recreated `dynamic_provider` wrapper. A mid-session switch rebinds the live provider/model for subsequent turns, preserves the availability gate (an unavailable target is refused with the prior selection intact), keeps the provider-visible conversation on a successful switch (as Pi `setModel` does) and on a refused one, refreshes the visible status/footer, and creates no provider/tool/archive side effects during selection. (The former no-tool `/model` command path was removed with the no-tool REPL in the 2026-06-20 cleanup; there is one product REPL.) |
| OpenAI Codex subscription auth | Implemented as separate provider | Pipy uses its own OAuth state under `${PIPY_AUTH_DIR:-~/.local/state/pipy/auth}/openai-codex.json`, modeled on Pi's Codex OAuth shape, and does not read Pi credentials. |
| `/login`, `/logout`, `/model`, `/settings` | Implemented narrow shell commands | Commands are local, late-bind provider selection or inspect safe local state, and do not create provider turns or archive auth material. In the product TUI `/settings` opens an interactive in-frame control dialog (`TerminalUi.run_settings_dialog`): it shows the safe active selection and per-provider local availability as read-only status rows (the same information the `settings_overlay_lines` builder exposes), plus actionable rows to change provider/model (reusing the `/model` selector), select the active theme (a theme picker, matching Pi — there is no `/theme` command), manage openai-codex auth (reusing the `/login`/`/logout` boundary), and toggle/clear optional persistent cross-session prompt history — all with no provider turn or tool call; the captured-stream (non-TTY) fallback prints the read-only `settings_overlay_lines` text. `/model` opens a keyboard-navigable selector (`TerminalUi.run_model_selector`) over `model_options()` with availability state and reasons, highlighted selection, an unselectable gate for unavailable or non-tool-capable providers, and a footer/status update plus provider rebind (conversation kept) on a successful choice (`/model <provider>/<model>` also switches directly). `/login [openai-codex]` and `/logout [openai-codex]` are executable in the product TUI through the `NativeReplProviderState` auth boundary: they run no provider turn and no tool call, clear the in-memory conversation, refresh model-option availability, and rebind the live provider/footer (logout resets the selection to the local default); interactive login output renders only on the live terminal (the inline frame is suspended around it and repainted afterward) and never reaches the session archive. (These commands ran in the no-tool REPL too before it was retired in the 2026-06-20 cleanup; the product tool-loop REPL is now the single surface.) |
| Startup orientation | Implemented Pi-parity pass | The shell prints Pi-shape compact startup chrome on stderr: title in bold `accent` with a single-space indent (Pi's `dark` theme colours, truecolor or 256-colour), one-line dim controls strip, `Type / to open the command menu` affordance, and a loaded-only `[Context]` section in Pi's `mdHeading` colour listing the context files the runtime loader composes (Pi's `AGENTS.override.md`/`AGENTS.md`/`AGENTS.MD`/`CLAUDE.md`/`CLAUDE.MD` candidates from the global pipy config root, the ancestors, and the workspace, formatted cwd-relative or `~`-abbreviated like Pi's `formatContextPath`). A `[Skills]` section lists the loadable skill names discovered from every skill root (packages, `.pipy/skills`, project `.agents/skills`, the global `<config>/skills`, `~/.agents/skills`, `--skill` paths) — the same names a user can run with `/skill:<name>`, sourced from the runtime loader the dispatcher uses (no longer a display-only directory scan). Chrome rendering is owned by the product tool-loop session through `pipy_harness.native.chrome`. |
| Active prompt state | Implemented | The product tool-loop REPL owns the separator-framed prompt and the two-row bottom footer/status. In real TTY tool-loop sessions, `pipy_harness.native.tui.TerminalUi` renders inline (no alternate screen): finalized blocks — startup chrome, submitted messages, settled assistant turns, settled reasoning, tool call/result rows, and notices — are committed once into the terminal's normal buffer, so the host terminal/multiplexer keeps them in native scrollback and the user can scroll up to review prior output in both a native terminal (Ghostty) and a multiplexer pane (zellij). Only a small live region (the bounded in-progress stream tail, the separator/input/separator frame, the optional slash menu, and the two footer rows) is redrawn in place, pinned at the bottom; committed history fills the full window height with the input/footer at the bottom rather than capping the frame to the upper half. Streamed reasoning rows render in italic dim via `ChromeStyle.dim_italic`, matching Pi's italic thinking voice and pipy's captured-stream fallback renderer. During active provider turns, the main thread keeps a raw-mode Escape/Ctrl-C watcher alive while the provider runs in a worker; Escape and Ctrl-C each truly cancel the in-flight provider request via a per-turn `CancelToken` (`pipy_harness.native.cancellation`) threaded into `ProviderPort.complete(...)` that shuts the live `urllib`/SSE connection down so the worker's blocking read raises `ProviderCancelledError` and is then best-effort joined, then clear the loader, suppress any late stream chunks, return to a usable prompt, and render Pi-style red `Operation aborted` (the aborted turn records the user prompt but no assistant/tool observation; cancellation is cooperative, so even a provider that ignored the token cannot mutate session/context state because the turn returns without appending one and late chunks are suppressed). The submitted-prompt shaded band matches Pi's three-row shape: spacer, prompt, spacer. Model-selected tool commands and result previews render as Pi-style shaded rows. `/copy` is an executable local command: it copies the most recent assistant answer through a safe OS clipboard command (`pbcopy`/`wl-copy`/`xclip`/`xsel`) or an OSC 52 terminal fallback, reports a local status notice, and creates no provider turn, tool call, or auth change. Typing `/settings` opens an interactive in-frame settings/control dialog (`TerminalUi.run_settings_dialog`) drawn in the live region (not a committed block): read-only status rows show the same safe provider/model/availability information the `settings_overlay_lines` builder exposes, and actionable rows change provider/model, select the active theme, manage openai-codex auth, and toggle/clear optional persistent cross-session prompt history — Up/Down move the highlight between actionable rows, Enter/Space act, the list windows with a scroll indicator when it overflows, and Esc/Ctrl-C/Ctrl-D cancel back to the input, all with no provider turn or tool call. The status line follows Pi's `[↑in ↓out …] [$cost[ (sub)]] used%/budget (suffix) … (provider) model • effort` shape: the catalog-priced cost appears when non-zero or on a subscription login, marked `(sub)` then (COST1). TUI verification includes a stdlib ANSI screen-cell model plus real-PTY product-path tests (`tests/test_native_coding_session_terminal_pty.py`) at Ghostty (100x40) and zellij (80x24) sizes that prove the inline renderer never enters the alternate screen, history scrolls into native scrollback while the input/footer stay pinned, the window's full height is used, and `/copy` runs locally with no extra provider turn; the same suite also drives the interactive `/model` selector over a real PTY (keyboard navigation, no provider turn during selection, footer/status update, and next-turn provider/model use). Typing `/model` opens an in-frame provider/model selector (`TerminalUi.run_model_selector`) with availability reasons, a highlighted selection, an unselectable gate for unavailable or non-tool-capable providers, and a provider rebind (conversation kept) plus footer update on a successful choice. The input editor now provides daily-driver ergonomics: in-memory (session-scoped) Up/Down prompt history recall with a preserved in-progress draft — plus optional persistent cross-session recall behind the `/settings` "persistent prompt history" toggle (off by default), which saves submitted prompts to a local-only, capped, owner-private state file (`PromptHistoryStore`; never the metadata-first session archive) and seeds a fresh session's recall from them — ANSI bracketed-paste (`ESC[?2004h`) so multi-line pastes insert literally as one undo-able edit and never submit on an embedded newline (the buffer keeps the literal text for submission, while the input renderer maps each embedded newline to a single-width `⏎` glyph for display while preserving literal submission), long editable prompts soft-wrap inside the input frame with dynamic height reserved, footer/status rows pinned, and cursor parking mapped across wrapped rows, per-edit Ctrl-Z/Ctrl-Y undo/redo, and poll-based resize handling that reads the live output terminal's `winsize` (with a best-effort SIGWINCH accelerator) and, on a size change, does a drift-independent clear-and-full-redraw (`_repaint_after_resize`) so a resize while idle, while the slash/model overlay is open, or while a turn streams repaints into a single coherent inline frame with no stale/overlapping rows and without entering the alternate screen (committed history stays in native scrollback). `/login`/`/logout` are executable here (see the `/login`, `/logout`, `/model`, `/settings` row). The real-PTY suite drives the full keystroke set: prompt-history recall edits and resubmits the expected prompt, bracketed paste inserts multi-line text without submitting (the live screen is parsed before Enter to assert the pasted newline renders as one `⏎` glyph on a single separator-framed input row at 80x24 and 100x40), long typed and pasted input soft-wraps with cursor insertion at 80x24 and 100x40, Ctrl-Z/Ctrl-Y restore line state before submit, fake auth login/logout flips availability with no provider turn, and a TIOCSWINSZ resize repaints coherently at 80x24 and 100x40 with no alternate screen — including a resize with a multi-line paste in the editor and a resize with long wrapped input, where the post-resize viewport is asserted to be a single coherent frame with the input/footer pinned and no stale rows before the literal prompt is submitted. The real-PTY suite also drives the interactive `/settings` dialog at 80x24 and 100x40: it opens the dialog, inspects the live overlay before any action, navigates between actionable rows, toggles persistent prompt history and clears it (asserting the live screen updates), resizes the terminal while the dialog is open (asserting a single coherent frame with the correct highlighted row and no stale rows), and cancels back to the separator-framed input — and a cross-session test proves persistent recall end to end (enable + submit in one session, recall with Up in a fresh session, then disable/clear and prove a third fresh session does not recall). tmux product-path artifacts continue to locate visible strings, cursor position, inferred input/footer rows, cell attributes, and final viewport text. The remaining interaction-comfort gaps on this track have since shipped (see [tui-workflow.md](tui-workflow.md), gated by `scripts/parity_checks/tui_workflow_conformance.py`): the `@` file picker (exact/prefix/substring ranking) and Tab path completion, `!`/`!!` shell shortcuts, `Shift+Tab` thinking-level and `Ctrl+P`/`Shift+Ctrl+P` model cycling, `Ctrl+O`/`Ctrl+T` tool-output/thinking folding, queued steering/follow-up during active turns, `Ctrl+V` clipboard / drag image references, the `/scoped-models` and `/hotkeys` overlays plus new `/settings` rows, and the terminal-native mouse-selection invariant (no xterm mouse-tracking enable sequences are ever emitted). |
| Settings / config / keybindings | Implemented | A Pi-style layered settings system ships in `pipy_harness.native.settings`: a global `<config>/settings.json` (on the `PIPY_CONFIG_HOME` → `${XDG_CONFIG_HOME}/pipy` → `~/.config/pipy` chain) plus a project `.pipy/settings.json`, with Pi migrations, one-level deep merge under project precedence, CLI/env overrides, parse-error isolation, and field-scoped lock-guarded writes that preserve unknown keys. `keybindings.json` (`pipy_harness.native.keybindings`) carries the default editor/app binding table (35+ app bindings, single key spec or array of alternatives), legacy-name migration, malformed-file fallback to defaults, and `/hotkeys` rendered from the resolved manager. Settings drive `defaultProvider`/`defaultModel`, `theme`, `quietStartup`, `promptHistory.enabled`, and `autocompleteMaxVisible` at startup, and `/settings` reports the resolved configuration. System-prompt inputs (`--system-prompt`, repeatable `--append-system-prompt`, `SYSTEM.md`/`APPEND_SYSTEM.md`, `--no-context-files`/`-nc`) reach the provider request with body-free metadata only; `retry.*`, `httpIdleTimeoutMs`, `transport`, `websocketConnectTimeoutMs`, and the OpenAI-Codex provider overrides now feed its complete request/stream retry, idle-timeout, and WebSocket/SSE selection policy, while `compaction.enabled` gates auto-compaction; scoped models (`enabledModels` + `/scoped-models` + Ctrl+P) constrain the model cycle; `pipy config` toggles resource enablement via `-pattern`/`+pattern`; `/reload` re-reads settings/keybindings/resources/theme; `/changelog` and a startup version-bump display ship alongside `--version` and a default-off, no-network update gate. Verified by `scripts/parity_checks/settings_config_conformance.py` (17 checks). A few display/workflow keys (editor padding, hardware cursor, clear-on-shrink, in-turn steering, `compaction.reserveTokens`/`keepRecentTokens`, `branchSummary`) and the interactive `pi config` TUI selector are accepted/reported but not yet live-applied, pending their runtime surfaces. |
| Terminal input runtime | Pi-parity `/` menu + Tab discovery | The default `auto` runtime selects the product TUI on real TTY tool-loop sessions and a stdlib-only `slash-menu` raw-mode line editor for the non-TTY/captured-stream line-editor fallback. In the product TUI, typing `/` opens a Pi-like command menu beneath the input separator with slashless command labels, dim descriptions, an accent-colored `→` selection row, Up/Down navigation, Enter to submit the selected command, Tab to accept without submitting, and Esc to close without exiting; it lists only local commands the tool-loop dispatcher can execute — `hotkeys`, `model`, `scoped-models`, `settings`, `login`, `logout`, `copy`, `compact`, `export`, `import`, `share`, `reload`, `changelog`, plus `skill`, each discovered prompt template as its own `/<template-name>`, and any discovered workspace custom `/<name>` commands, then `exit`, `quit` — so the menu stays honest (the menu windows to the `autocompleteMaxVisible` setting (Pi default 5) with a scroll indicator, so later rows may scroll below the fold but remain reachable). `settings` opens the interactive settings/control dialog described under Active prompt state, `model` opens the interactive provider/model selector, `login`/`logout` run the OAuth auth boundary without a provider turn, `copy` copies the last answer to the clipboard locally, `compact` reduces the provider-visible context in place while keeping recent turns plus a safe summary, and export/import/share operate on the native product session tree. Outside the slash menu, Up/Down recall prompt history (in-memory, plus optional persistent cross-session recall when enabled in `/settings`), bracketed paste inserts multi-line text literally, and Ctrl-Z/Ctrl-Y undo/redo line edits; the inline frame is resize-aware (poll-based `winsize` reads plus a best-effort SIGWINCH flag). The product TUI now also owns the shipped `@` file picker, forced Tab path completion, clipboard/drag image references, shell shortcuts, thinking/model hotkeys, folding, queued steering/follow-up, overlays, and the terminal-native mouse-selection invariant. The broader stdlib/prompt-toolkit/readline fallbacks remain line-oriented discovery paths for captured streams and non-product TTY fallback; they keep slash-command completion and static path/reference completions but do not carry the full product-TUI workflow. |
| Read tool | Implemented (model-driven) | The model-driven `read` tool follows Pi's `read` (READ1): `path` plus optional 1-indexed `offset` and `limit`, output truncated to 2000 lines or 50 KB, and Pi's `[Showing lines X-Y of N. Use offset=M to continue.]` / `[N more lines in file. Use offset=M to continue.]` notices, so the model pages through long files. There is no size cap and no binary, non-UTF-8 or secret-shaped refusal. Paths resolve like Pi's `resolveReadPath` (READ2): relative to the working directory or absolute, `~` expanded, everything else as written (a leading `@` and Unicode spaces are part of the name, Pi 1.12), then the macOS screenshot/NFD/curly-apostrophe and plain-space spellings tried, and no deny list (`.git`, `.gitignore` matches, generated directories and suffixes, and paths outside the workspace such as the `bash` full-output temp file all read). Images (JPEG, PNG, GIF, WebP, BMP) are attached as Pi attaches them: with Pillow (the `images` extra) a BMP is converted to PNG and a larger image is resized as `images.autoResize` says, with Pi's hint lines; without Pillow a larger image or a BMP is omitted with Pi's text (READ-IMG). It is a default tool of the product tool-loop REPL. In real TTY tool-loop sessions, a successful read shows only Pi's `read <path>:<range>` row (or `[skill] …` / `read resource …` / `read docs …`) until Ctrl+O expands it (TOOLS3); the excerpt is still sent back to the model as the tool observation. (The explicit `/read` command was removed with the no-tool REPL in the 2026-06-20 cleanup.) |
| Provider-visible file context | Implemented for user-directed `@file` | A genuine user prompt that names workspace files with `@path` loads bounded UTF-8 excerpts into the next provider request in the product tool-loop REPL, de-duping references and resolving through the model-selected `read` tool (Pi's `resolveReadPath`, any path; at most 2000 lines or 50 KB per file, with Pi's continuation notice), so missing, directory and image paths fail closed with safe local diagnostics while the user's literal prompt is preserved; only safe counters reach the archive. (The `/ask-file` command was removed with the no-tool REPL in the 2026-06-20 cleanup.) |
| Write/edit capability | Implemented in the model-driven tool loop | The model-driven tool loop exposes Pi's `write` and `edit` (READ2b): both resolve any path like `resolveToCwd` with no deny list or size cap; `write` creates parent directories and overwrites; `edit` applies `edits[]` of exact (or Pi-fuzzy) `oldText`/`newText` replacements with Pi's error texts, keeps a BOM and CRLF endings, and shows Pi's numbered diff. Deviation: `edit` refuses a file that is not valid UTF-8 instead of writing U+FFFD for its other characters. Mutations of one file are serialized like Pi's `withFileMutationQueue`. `edit` is the sole edit tool. (The human-mediated `/propose-file` + `/apply-proposal` flow and `NativePatchApplyTool` review path were removed with the no-tool REPL in the 2026-06-20 cleanup.) |
| Verification after changes | Not a separate Pi-parity feature | The former pipy-specific `/verify just-check` command was removed because Pi has no matching built-in slash command; Pi-style verification happens through the model-visible `bash` tool and future extension/project policy. |
| Session records | Intentional two-store design | Like Pi, pipy's private native product session tree stores full conversation/tool content for resume, branching, compaction, and export. A separate optional `pipy-session` JSONL/Markdown workflow archive stores summary-safe metadata only and is not the product session source. |
| Search/inspect | Implemented for pipy records | `pipy-session list/search/inspect/export/resume-info/verify` operates over finalized metadata records, not full transcripts, and now surfaces safe resume/branch/compaction metadata read-only (lineage relationship + branch label in `list`; relationship, parent id, and `compaction_event_count` in `inspect`; a `resume` lineage object and `compaction_event_count` in `export`; branch/parent/compaction fields in `resume-info`). All catalog commands reject malformed, ambiguous, symlinked, active (`.in-progress`), or out-of-archive records without printing raw event bodies or unsafe labels. The `reflect` surface was removed in the 2026-05-26 code-quality audit cleanup. See backlog Track CQ-A. |
| Print-like one-shot mode | Implemented | `pipy repl --print`/`-p "<prompt>"` runs one non-interactive turn and prints only the final assistant text to stdout (Pi `-p`), and `pipy repl --mode json "<prompt>"` emits the full Pi-shaped session event stream as LF-only JSONL (`docs/automation-rpc.md`). `pipy run --agent pipy-native` remains the metadata-recording one-shot path; the legacy metadata-only `--native-output json` flag was **removed** in the 2026-06-20 cleanup (callers use `--mode json`; the removed flag emits guidance). |
| Subprocess wrapping | Implemented as support path | `pipy run --agent custom|codex|claude|pi -- ...` records conservative lifecycle metadata around another command, but this is not the product runtime. |
| Context-file discovery (`AGENTS.md`, `CLAUDE.md`, ...) | Implemented Pi-parity pass (CTX1) | `pipy_harness.native.workspace_context.discover_workspace_instructions` ports Pi `loadProjectContextFiles` (`resource-loader.ts`): per directory the first of `AGENTS.override.md`, `AGENTS.md`, `AGENTS.MD`, `CLAUDE.md`, `CLAUDE.MD`; the global pipy config root (Pi `agentDir`; `PIPY_CONFIG_HOME`, `${XDG_CONFIG_HOME}/pipy`, `~/.pipy`, `~/.config/pipy`) first, then ancestors root-most first and cwd last; Pi's linked-worktree shadowing (`findShadowedContextFile`); not trust-gated. The files enter the system prompt as Pi's `<project_context>` section with `<project_instructions path="...">` blocks. Symlinked candidates are followed like Pi (the former pipy symlink-escape guard was removed). Kept pipy deviations: 64 KiB per-file / 256 KiB total caps, canonical-path dedup (a superset of Pi's path-string dedup), and a metadata-only archive surface (path label, sha256, byte length). See [Context and system prompt files](usage.md#context-and-system-prompt-files). |
| Workspace skills and prompt templates | Implemented Pi-parity pass | The `skills`, `prompt_templates`, and shared `_resource_files` discovery modules were reintroduced **with** a runtime consumer (the prior 2026-05-26 audit cleanup had removed them as dead code). `/skill:<name> [args]` runs a skill as Pi's `<skill>` block (drawn as Pi's collapsible `[skill]` box), and each discovered prompt template is invokable as its own `/<template-name> [args]` command, in the product tool-loop REPL via `pipy_harness.native.resources`; only safe metadata (path label, sha256, byte length, truncated, name) reaches the archive. Discovery enforces secret-shaped-name, binary-content, ignored/generated, and oversized rejection (a pipy deviation Pi's loaders do not have; backlog "Skills and prompt"). (The 2026-06-20 cleanup removed the pipy-only `/template` wrapper — Pi has no literal `/template` — so templates register as `/<name>` like Pi.) Discovery follows Pi's order and layout (CTX1): packages, `.pipy/skills` (Pi `.pi/skills`) and project `.agents/skills` from cwd up to the repository root (both trusted only; `.agents/skills` in any ancestor also makes a project need trust), the global `<config>/skills`, `~/.agents/skills`, then `--skill` paths (prompt templates likewise); a `SKILL.md` directory is one skill; a skill without a frontmatter `name` is named after its directory; `disable-model-invocation: true` keeps a skill out of the prompt; plain `.md` files count at the top of `pi`-layout roots and below the top of `.agents/skills`; `.gitignore`/`.ignore`/`.fdignore` apply; a skill without a description is dropped; first name wins. Every skill root follows symlinks like Pi (a skill directory or file symlinked in from elsewhere loads; a symlink cycle is walked once), and the global resource root uses the shared config-home chain including `~/.pipy`. Remaining deviation: a skill's `<location>` is its real (symlink-resolved) path rather than Pi's found-at path. Every store follows symlinks like Pi. pipy's own system-prompt skill advertisement is wired: when the `read` tool (or else `bash`) is active, discovered skills are advertised in the tool-loop system prompt as Pi's `<skills>` section with `<available_skills>` entries (per-skill `<name>`, `<description>`, and absolute `<location>`, XML-escaped, matching Pi's `formatSkillsForPrompt`), and the model loads a skill body on demand via `read` by its absolute location (including global skills outside the workspace; `read` opens any path, READ2). The archive-safe skill metadata is unchanged (path label, sha256, byte length, truncated, name only). |
| Custom slash commands | Implemented Pi-parity pass | The `custom_commands` discovery module is reintroduced with a dispatcher consumer: workspace/global `.pipy/commands/<name>.md` files run as `/<name>` through the same local-command boundary as built-ins (reserved built-in names cannot be shadowed), expanding `$ARGUMENTS`/`$1..$9` into a bounded provider turn. Valid custom commands appear in the product tool-loop TUI slash menu. Unsupported/unsafe commands fail closed with no provider turn. |
| Themes / color schemes | Implemented | `pipy_harness.native.themes` is the palette registry (`pi` default, Pi's `dark` theme with the thinking-level editor border (DF1-F7), plus `high-contrast` and `ocean`) behind `chrome.ChromeStyle`, which renders through the active `ChromePalette`. Theme selection lives in the `/settings` dialog (a theme row + picker, matching Pi, which has no `/theme` command — the pipy-only `/theme` command was removed outright in the 2026-06-20 cleanup); the chosen theme persists to a non-secret `NativeThemeStore` and resolves per render through `PIPY_THEME` (env override > store > default), so the next chrome frame repaints with the new palette. The palette only changes *which* ANSI codes are emitted: `chrome_style_for` decides color enablement (NO_COLOR / non-TTY → plain) before a palette is consulted, so a theme never overrides the no-color contract. Behavior check: `scripts/parity_checks/theme_behavior.py`. |
| Streaming provider output | Codex incremental; buffered completion fallback | The [streaming output contract](harness-spec.md) closed parity-criterion row C14. The [capability/evidence matrix](provider-capabilities.md) distinguishes Codex event streams from ordinary buffered JSON adapters. `ProviderPort.complete(..., stream_sink=...)` exposes an optional synchronous chunk sink; `OpenAICodexResponsesProvider` forwards each parsed `response.output_text.delta` event through it. In real TTY tool-loop sessions, `TuiToolLoopRenderer` routes streaming text into the active assistant-output region and clears the transient working region. Captured streams keep the deterministic `_ToolLoopRenderer` fallback and `pipy run --stream` keeps the stdout/stderr split for automation use. |
| Tool call / output rendering | Pi tool rows (TOOLS3) | Real TTY tool-loop sessions draw each call as Pi's `ToolExecutionComponent` (`native/tool_rows.py`): one padded box, pending then success/error background, with Pi's per-tool renderers for read/grep/find/ls/write/edit/bash (collapsed/expanded limits, `[Truncated: …]` warnings from the result's `details`, compact `read` classification, edit's diff preview with word highlights, bash's last-5-lines preview and `Took`), extension `render_call`/`render_result` and Pi's generic fallbacks; Ctrl+O re-renders every row, live and restored (see `docs/tui-workflow.md` "Tool rows"). Captured streams still use `_ToolLoopRenderer`'s readable stderr blocks. A running `bash` row ticks `Elapsed` every second (DF1-F7). Deviations: no syntax highlighting or file links (TOOLS3b). |
| Cross-repo inspection | Implemented (Pi paths) | Model-driven `read`/`ls`/`grep`/`find` resolve any path like Pi's `resolveToCwd` (READ2): relative to the working directory or absolute, `~` expanded, no deny list, so sibling repositories are read by absolute or `../` path. `--read-root`, `PIPY_READ_ROOTS` and the pipy-only `Reference roots` system-prompt block were removed with it. `write` and `edit` resolve paths the same way (READ2b). `ls` lists every entry; `grep` and `find` leave out only what `rg --hidden` and `fd --hidden` leave out (`.git` is searched; `.gitignore` inside a repository, and for `find` also outside one, `.ignore`, `.rgignore`/`.fdignore`, `info/exclude` and the global git excludes file apply; that file's rules are rooted at the working directory, which `grep` takes as a path's prefix by whole components as rg 16 does, so with the working directory `repo/sub` a global `subd/` line also leaves out `repo/subd/`, while rg 15 keeps it, and `find` strips it as a string prefix as fd does). `ls` sorts with a Node-measured approximation of Pi's `localeCompare` (TOOLS2). `read` and `grep` return content unfiltered like Pi's (READ1, TOOLS1), and `grep` skips only binary files. `grep`, `find` and `ls` follow Pi's parameters, limits and notices (TOOLS1): `grep` runs `rg` when installed and otherwise a Python search with rg's rules, and `find` walks in Python with `fd --glob`'s rules; both Python walks share `tools/ignore_walk.py` and are differential-tested against the real binaries. |
| Image/binary attachment loading | Implemented (provider-visible) | `pipy_harness.native.image_attachment` resolves `@image:<path>` (alias `@img:`) references in a genuine user prompt into bounded, fail-closed image attachments: it resolves paths like the `read` tool (Pi `resolveReadPath`, any path, READ2), validates type by magic bytes (PNG/JPEG/GIF/WebP only — arbitrary binary fails closed), and caps per-image (5 MiB), per-turn (4 images), and aggregate (16 MiB) size. Loaded images travel on `ProviderRequest.attachments` and the Anthropic, OpenAI-Responses, and Google adapters render them as native image content blocks attached to the current user message. The product tool-loop REPL wires resolution in. The metadata-first archive records only safe metadata — media type, byte count, sha256, counts — never the raw base64 bytes. Behavior check: `scripts/parity_checks/attachment_behavior.py`. |
| Session compaction | Implemented (live) | `pipy_harness.native.agent.history` is the pure mechanical transformation over canonical in-memory provider-visible history; the product session retains enablement, thresholds, exact counts-only summary formatting, provider-prompt injection, extension ordering, and durable writes. An explicit `/compact` local command and an automatic threshold reduce retained context while keeping recent turns. The reducer cuts only at `AgentUserMessage` group boundaries, so compaction never orphans a tool result or reorders a tool-call/observation pair. Extension `deliverAs=nextTurn` context is a detached identity overlay visible on every provider iteration of exactly the next accepted run, while automatic compaction continues over durable history during that run. The overlay enters neither the canonical run result, an additional product `MessageEntry`, nor the metadata-only archive; the original bounded extension `CustomMessageEntry` remains durable. Provider/model state, usage counters, prompt history, the TUI frame, manual `/compact`, and public session shapes remain stable. Compaction is recorded as metadata-only counters (`native.session.compacted` events; `compaction_count`), never raw content. |
| Session branching/forking | Implemented (native session tree) | Branching/forking is the native product session tree: in-session `/tree` creates sibling branches in place, `/fork` creates a new native session file from a selected user point, `/clone` duplicates the active branch, and `--fork <path\|id>` forks at startup (forked files record `parentSession`). The old pipy-only metadata-only `pipy repl --resume <stem> --branch <label>` flow is **retired** as of 2026-06-09. See [session-tree.md](session-tree.md). |
| SDK / RPC embedding | Implemented | `pipy_harness.sdk` exposes the persistent product-session factories, types, events, snapshots, and `ProviderPort` for in-process headless Python embedding; see [sdk.md](sdk.md). Pi-style out-of-process stdin/stdout JSON/RPC automation has **shipped** — `pipy repl --mode json`/`--mode rpc`/`--print` (`docs/automation-rpc.md`), gated by `scripts/parity_checks/automation_rpc_conformance.py --json`. `pipy run --agent pipy-native` remains its separate one-shot CLI surface. Network/socket daemons remain deferred. |

## Still To Slopfork

The current 49-row form of the legacy parity criterion (see
`docs/parity-criterion.md`) is complete: 49/49 with 10 big features green. The
former C12 transcript-sidecar row was removed with that retired pipy-only
surface. Future roadmap work
uses the post-baseline product-surface matrix in that document plus the gap
list below, not the completed 80% score alone. D4 (skills loading), D5 (prompt templates),
and D6 (custom slash commands) went green earlier: the discovery helpers were
reintroduced **with** a runtime consumer (`pipy_harness.native.resources`)
wired into the product tool-loop REPL, and their parity-score checks were
upgraded from `test -f path` rubber-stamps to behavior checks that seed a
trusted temp-workspace resource and assert the dispatcher resolves it to a
bounded provider turn.
E2 (session compaction) and E3 (session branching) are now green too: live
compaction (`/compact` plus an automatic threshold) and the branch/fork
workflow ship through real product paths. E3's original metadata-only
`pipy repl --resume <stem> --branch <label>` flow has since been superseded by
the native session tree (`/tree`/`/fork`/`/clone`/`--fork`) and retired; the
parity-score rows were rewritten from file-existence rubber-stamps to behavior
checks that seed temporary records and prove the
runtime behavior (`scripts/parity_checks/compaction_behavior.py` and
`scripts/parity_checks/branching_behavior.py`).

The Pi-style **native product session tree** now ships as the product session
source of truth for pipy-native (see [session-tree.md](session-tree.md)). A
private append-only JSONL store under
`~/.local/state/pipy/native-sessions/--<encoded-cwd>--/<timestamp>_<uuid>.jsonl`
holds the raw conversation tree; `/session`, `/name`, `/new`, `/tree`,
`/resume` (interactive picker overlay + non-TTY subcommands), `/fork`,
`/clone`, durable `/compact`, branch summaries, and the full Pi startup flag
set (`-c`/`-r`/`--session`/`--session-id`/`--session-dir`/`-n`/`--name`/
`--fork`/`--no-session`, with the Pi mutual-exclusion errors and the
cross-project `--session` fork prompt) all read and write it through the
product runtime. `pipy-session` remains a separate metadata-only archive and
is **not** the product session source. The deterministic conformance gate
`scripts/parity_checks/session_tree_conformance.py --json` and the
`scripts/parity_checks/session_tree_pi_comparison.py --json` Pi comparison
prove the full workflow end to end.
All 49 current legacy rows are ✅. B7 (`bash`) is green as a real shell matching Pi (arbitrary
commands in the workspace, combined bounded output, optional timeout); D7
(themes), D8 (image
attachments), and E5 (dynamic provider swap) are behavior checks that
exercise the real product paths (`scripts/parity_checks/bash_behavior.py`,
`scripts/parity_checks/theme_behavior.py`,
`scripts/parity_checks/attachment_behavior.py`, and
`scripts/parity_checks/dynamic_provider_behavior.py`). The boundaries below
remain Pi-class surfaces that pipy has not yet closed:

- Full interactive terminal UI parity beyond the current tool-loop TTY shell.
  **The Pi-style TUI/editor workflow track has shipped** (see
  [tui-workflow.md](tui-workflow.md), gated by
  `scripts/parity_checks/tui_workflow_conformance.py`): the `@` file picker with
  Pi exact/prefix/substring ranking, general Tab path completion, `!`/`!!` shell
  shortcuts, `Shift+Tab` thinking-level and `Ctrl+P`/`Shift+Ctrl+P` model
  cycling, `Ctrl+O`/`Ctrl+T` tool-output/thinking folding, queued
  steering/follow-up during active turns, true provider-request cancellation,
  the `/scoped-models` + `/hotkeys` overlays and new `/settings` rows, the
  `/thinking` command and selector (UX1), and the terminal-native mouse-selection invariant (the renderer never enables xterm
  mouse tracking). Prompt history recall, bracketed paste, undo/redo, resize
  handling, the interactive `/settings` control dialog, and optional persistent
  cross-session prompt history shipped earlier. Remaining UI work is a fuller
  framework (e.g. extension-registered UI surfaces) once the extension platform
  exists.
- Clipboard-pasted images **now ship**: `Ctrl+V` reads an OS clipboard image
  (pngpaste / wl-paste / xclip), writes it to an owner-only temp file, and inserts an `@image:` reference that attaches on
  submit; terminal drag-drop of a file path becomes an `@image:`/`@path`
  reference. A genuine prompt naming a workspace image with `@image:<path>`
  loads it as a bounded, type-validated provider-visible image block in both
  REPL modes, and `@file`/`@path` text reads load bounded excerpts into the
  next provider request. Image bytes never reach the metadata archive.
- Broader context/resource loading beyond user-directed `@file` excerpts and
  bounded per-session file reads.
- Extension/package parity beyond the landed Python core: installed local-path
  and managed git package runtime composition now ships for extensions, skills,
  prompts, and themes (skills and prompts first, as in Pi; extensions and
  themes at lowest precedence) with `+/-pattern` filters, package
  `update` refreshes managed git caches, per-run source-loading flags now load
  explicit extension/skill/prompt-template/theme paths while matching `--no-*`
  flags disable default discovery, and live-session hooks now cover
  `user_bash`, `before_provider_request`, session/tree/compaction gates,
  dynamic active tool/model/thinking controls, simple `ctx.ui`
  select/input/confirm/editor/status/working primitives plus editor text
  helpers, and the first custom
  session-entry/message-rendering slice (`api.register_message_renderer` plus
  `ctx.append_entry`). Pi-level rich TUI extension UI, live tool-render
  invalidation (beyond the landed render-once snapshot), broader dynamic
  extension flag integration, PyPI/npm package sources, and the RPC extension-UI
  channel remain future work. Extension OAuth-provider `/login` wiring,
  session-manager read/name/label helpers, footer branch-change callbacks, and
  idle custom-message delivery have shipped.
- Network-transported RPC (the in-process Python SDK and stdin/stdout JSON/RPC
  mode ship; a long-running daemon, socket transport, or wire protocol remains
  explicitly deferred).
- Provider registry and broad provider/model catalog follow-ons.
- Per-message usage and cost (JSON/RPC message `usage`, session-tree
  persistence, resumed-session totals, totals across model switches, and Pi's
  `/session` Cost section; backlog USAGE1), and Pi's footer token semantics
  (uncached `↑`, latest-message `CH`). Catalog-priced session cost and the
  Pi-shaped footer cost segment shipped with COST1.
- Project-defined verification policy beyond the Pi-style `bash`/extension-gate workflow.

## Architecture Differences From Pi

```mermaid
flowchart LR
  subgraph Pi[Pi reference architecture]
    PiModes[Interactive, print, RPC, SDK modes]
    PiAgentSession[AgentSession]
    PiAgent[pi-agent-core Agent]
    PiAI[pi-ai providers and models]
    PiTools[read, write, edit, bash tools]
    PiSessions[Tree JSONL sessions]
    PiExt[Extensions, skills, prompts, themes]
  end

  subgraph Pipy[Pipy current architecture]
    PipyModes[Interactive, print, JSON, RPC]
    PipyComposition[Native product composition]
    PipyCoding[Headless coding session]
    PipyAgent[Canonical AgentLoop]
    PipyProviders[ProviderPort providers]
    PipyTools[Bounded tool capabilities]
    PipySessions[Private full-content session tree]
    PipyUi[Inline TUI / automation projections]
    PipyCompat[pipy run / narrow SDK compatibility]
    PipyArchive[Metadata-only workflow archive]
  end

  PiModes --> PiAgentSession --> PiAgent --> PiAI
  PiAgentSession --> PiTools
  PiAgentSession --> PiSessions
  PiAgentSession --> PiExt

  PipyModes --> PipyComposition --> PipyCoding --> PipyAgent
  PipyAgent --> PipyProviders
  PipyAgent --> PipyTools
  PipyAgent --> PipySessions
  PipyAgent --> PipyUi
  PipyCompat --> PipyProviders
  PipyCompat --> PipyArchive

  classDef pi fill:#fff7ed,stroke:#c2410c,color:#111111;
  classDef pipy fill:#eef2ff,stroke:#1d4ed8,color:#111111;
  class PiModes,PiAgentSession,PiAgent,PiAI,PiTools,PiSessions,PiExt pi;
  class PipyModes,PipyComposition,PipyCoding,PipyAgent,PipyProviders,PipyTools,PipySessions,PipyUi,PipyCompat,PipyArchive pipy;
```

Pi's mode-shared behavioral center remains `AgentSession`, which composes agent
state, model/thinking management, persistence, extensions, bash, compaction,
and branching. Current Pi also has `AgentSessionRuntime` for replacement and
lifecycle plus `AgentSessionServices` for cwd-bound model/settings/resources,
so it is not one undifferentiated owner.

Pipy's primary product center is intentionally layered:

- `coding/session.py` is the composition root over the headless coding
  session and canonical `AgentLoop` for interactive, JSON, print, and RPC
  modes.
- `NativeHarnessCompatibilityRuntime` owns only the metadata-fixture
  `pipy run` / narrow SDK compatibility path and reuses the canonical
  provider-turn executor. The tool-loop product session and canonical
  `AgentLoop` own interactive, JSON, print, and RPC product execution. (The
  former `NativeNoToolReplSession` was removed in the 2026-06-20 cleanup; there
  is one product REPL.)
- the private native session tree owns full product history; and
- `HarnessRunner`, `pipy_session.recorder`, and `pipy_session.catalog` own only
  the compatibility/capture and metadata-workflow lifecycle.

That split is deliberate. Pipy is using clean-architecture boundaries while it
bootstraps, so effectful adapters cannot silently become the product core.

## Key Design Differences

| Topic | Pi | Pipy |
| --- | --- | --- |
| Language and package shape | TypeScript monorepo with `coding-agent`, `agent`, `ai`, `tui`, and related packages. | Python package with `pipy_harness` and `pipy_session`. |
| Main runtime center | `AgentSession` over the agent core, with separate runtime/services owners for replacement and cwd-bound dependencies. | Product composition → headless coding session → canonical `AgentLoop`; `HarnessRunner` is compatibility/capture ownership, not the product center. |
| UI | Rich TUI with editor, footer, selectors, overlays, and extension UI. | Product tool-loop sessions use a pipy-owned inline-scrollback TUI (committed history in native scrollback, live input/footer frame pinned at the bottom, full window height) with prompt/footer ownership, slash menu, submitted prompt bands, tool rows, active assistant output, active-Escape abort rendering, an interactive `/settings` control dialog, an interactive `/model` provider/model selector, executable `/login`/`/logout`, and daily-driver editor ergonomics (prompt history with optional persistent cross-session recall, bracketed paste, undo/redo, resize handling). The captured-stream (non-TTY) fallback is line-oriented with compact startup chrome and a state-aware prompt label. Accepted or typed `@path` references in a submitted prompt load bounded excerpts into the provider request (see "Provider-visible file context"). Built-in model/settings/trust/tree/scoped/session/custom overlays ship behind typed ownership; richer extension-composed multi-widget UI remains deferred. (The former no-tool line-oriented REPL was retired in the 2026-06-20 cleanup; there is one product REPL.) |
| Session storage | Full tree JSONL sessions with parent links, branching, compaction, and resume workflows. | Two stores by design. The Pi-style **native product session tree** (`pipy_harness.native.session_tree`, private append-only JSONL under `~/.local/state/pipy/native-sessions/--<encoded-cwd>--/`) is the product session source of truth: full conversation history with parent links, in-place `/tree` navigation, sibling branches, `/fork`/`/clone`, durable `/compact` entries, branch summaries, labels, naming, the interactive `/resume` picker overlay (search/scope/sort/named/rename/delete), and the full `-c`/`-r`/`--session`/`--session-id`/`--session-dir`/`--name`/`--fork`/`--no-session` startup flag set (mutual exclusion + cross-project fork prompt). The separate metadata-first `pipy-session` archive (immutable JSONL + Markdown summaries under `pipy/YYYY/MM`) stays a summary-safe catalog/learning surface and is **not** the product session source; it records only safe lineage/compaction counters. The full behavior, the conformance gate, and the Pi comparison are specified in [session-tree.md](session-tree.md). |
| Tool model | Model-visible read, write, edit, and bash tools are core defaults. | The product tool-loop REPL exposes exactly seven built-in tools, in provider-visible order: `read`, `ls`, `grep`, `find`, `write`, `edit`, `bash`. `edit` is the sole edit tool; `bash` is a real shell matching Pi (arbitrary commands in the workspace, combined bounded output, optional timeout), with only metadata recorded at the archive boundary. Output bounding is internal rather than agent-visible. See the [Native Tool Boundaries](harness-spec.md#native-tool-boundaries). |
| Approval posture | No permission popups for the normal product workflow. | Same direction for explicit REPL read/context commands, while non-interactive request objects still carry policy and authority data. |
| Provider access | Broad provider/model registry through Pi's AI package, including subscription and API-key paths. | Fourteen real providers behind `ProviderPort` plus the fake bootstrap (xAI and GitHub Copilot reuse the Responses, Anthropic Messages and Chat Completions adapters), now fronted by a pipy-owned catalog foundation (`native/catalog.py`/`catalog_data.py`) with multiple rows per provider, a `models.json` custom-provider/override loader (`native/models_json.py`), the layered matcher (`native/model_resolver.py`), auth helpers + availability gate (`native/auth_store.py`), the stdlib OAuth registry for Anthropic/Copilot/Codex (`native/oauth_providers.py`), thinking helpers (`native/thinking.py`), routing config (`native/routing.py`), `--list-models [search]`, the full-catalog `/model` selector + direct `/model <ref>` through the shared resolver, extension-registered provider rows, and catalog-driven product construction (`native/provider_construction.py`, `native/catalog_state.py`). ds4 is reframed as a `models.json` custom provider (`native/ds4.py`). Catalog construction now covers the OpenAI-compatible Chat Completions family, implemented catalog-constructed non-completions API families, `pipy run` one-shot construction, startup `--native-provider`/`--native-model` resolution, and extension-provider catalog wiring through the shared resolver; the conformance gate covers Verification-Plan items 1-25 with fake HTTP/product-path assertions. The `xai` and `github-copilot` providers (with `/login github-copilot` device-code login) have shipped. Remaining provider-access gaps are live Anthropic login UX (Vertex API-key/Express auth, Anthropic adaptive thinking, and Azure URL/api-version parity have shipped); `openai-codex-responses` is now built by the total construction boundary threading its settings-derived retry policy; see `docs/provider-catalog.md`. |
| Extension system | First-class extensions, skills, prompt templates, themes, custom commands, and UI hooks. | **Partial, Pi-shaped but not Pi-equivalent.** The Python extension runtime covers local activation, tools/hooks, provider registration, package resources, project trust, request-header mutation, true-idle settlement, rich rendering/UI helpers, and cache-friendly dynamic tool loading for Anthropic plus OpenAI/Codex Responses. Remaining gaps include Kimi deferred tools, broader component/overlay parity, richer multi-widget UI, live tool-render invalidation, remote package sources, and RPC extension UI. See [extension-api.md](extension-api.md). |
| Privacy posture | Full Pi sessions are native product transcripts. | Pipy's private native product tree is likewise full-content. Its separate workflow archive is metadata-only and excludes prompts, model output, provider payloads, file contents, command output, and auth material by default. |
| External agent wrapping | Pi is itself the product. | Pipy can wrap external CLIs for conservative capture, but external wrappers are not the product runtime. |
| Verification | Pi exposes broad bash/tool capability. | Pipy now relies on the Pi-style model-visible `bash` tool for verification-like workflows; a separate project-defined verification policy remains future work. |

Pi's README describes `read`, `write`, `edit`, and `bash` as core defaults; its
active coding-agent manifest also supplies `ls`, `grep`, and `find`. The table
compares the exact seven-tool product posture rather than unregistered helper
modules.

## Pipy Layering Compared With Pi

Pi integrates more behavior inside its session and agent abstractions because it
already has a mature product surface. Pipy keeps sharper early boundaries:

- Domain value objects in `pipy_harness.native.models` define safe request,
  result, policy, and storage metadata.
- Provider adapters implement only `ProviderPort.complete()`.
- Tool boundaries implement explicit read, patch apply, and verification
  request shapes.
- The harness runner is the only layer that coordinates archive finalization.
- The catalog is read-only and never repairs, imports, or indexes raw records.

This means pipy currently has less product capability, but the code more
clearly separates:

- pure or mostly pure domain data,
- orchestration control flow,
- provider adapters,
- workspace effects,
- recorder/archive effects,
- and external subprocess capture.

## Compatibility Rules

Future Pi parity work should preserve these pipy-specific rules:

- `pipy-native` remains the product runtime.
- Codex, Claude, Pi, and arbitrary subprocess wrapping remain capture/reference
  paths unless the product direction explicitly changes.
- The private native product session retains full conversation/tool content;
  raw prompts, model output, provider responses, stdout, stderr, command output,
  file contents, patches, diffs, secrets, credentials, tokens, private keys,
  and sensitive personal data stay out of the separate metadata workflow
  archive by default.
- User-visible runtime behavior and docs must stay aligned in the same change.
- Broad features should land as small named boundaries, with focused tests,
  `just check`, docs updates, and review.

## Reading The Current Roadmap

Use these docs together:

- [Architecture](architecture.md) explains what exists now and where it lives.
- [Backlog](backlog.md) is the forward-planning index for slices and parity
  tracks.
- [Harness Spec](harness-spec.md) records detailed rationale and deferred
  design.
- [Session Storage](session-storage.md) is the archive and privacy policy.
