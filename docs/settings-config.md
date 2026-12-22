# Pi-Style Settings, Config, and Keybindings Parity

Status: target specification researched from the local Pi reference on
2026-06-02; **June baseline implemented and shipped 2026-06-03**, with current
Pi `0.80.6` follow-ons refreshed through 2026-07-16 (see the per-section
"Shipped" notes and the conformance gates below).

This document defines the pipy target for real feature parity with Pi's
settings/config/keybindings system through pipy-owned Python boundaries. It is
not a TypeScript port. This surface now ships: a layered settings system
(`pipy_harness.native.settings`), a configurable `keybindings.json` (single or
alternative key specs per action) with `/hotkeys`, scoped models with Ctrl+P
cycling, transport/delivery + compaction/retry/branch-summary settings (honored
where a runtime surface exists, otherwise accepted + round-tripped + reported),
system-prompt replace/append inputs, resource-enablement config (`pipy config`),
context-file discovery toggles (`--no-context-files`), `/reload`, `/changelog`,
and a `--version` surface with a default-off update check. The objective for this
track was full Pi-equivalent settings capability, not a metadata-only subset; its
June baseline is verified by `scripts/parity_checks/settings_config_conformance.py`.
Current Pi adds a project-trust/default/CLI-override workflow, project-local
`config -l`, prompt-cache miss notices, automatic theme mode, output padding,
and additional editor/shell settings. The complete project-trust track now
ships, including the runtime gate, saved/session decisions, CLI overrides,
extension decision/read APIs, and `config -l` integration; it is covered by
`scripts/parity_checks/project_trust_conformance.py`. Prompt-cache miss notices,
automatic theme mode, output padding, and the additional editor/shell settings
remain follow-ons. Model-aware `max` thinking shipped separately on 2026-07-14.
The sections below keep the full target spec and add a "Shipped" note where the
delivered behavior or a deliberate divergence needs calling out.

## Sources

Researched from the local reference checkout at `/Users/jochen/src/pi-mono`,
especially:

- `packages/coding-agent/src/core/settings-manager.ts` — settings schema,
  global+project discovery, deep-merge precedence, per-field modified tracking,
  lockfile-guarded writes, and the `migrateSettings` migrations.
- `packages/coding-agent/src/core/keybindings.ts` — `KEYBINDINGS` definitions
  (35+ app bindings layered on `TUI_KEYBINDINGS`), single-or-alternative
  bindings, the `keybindings.json` schema (string or `string[]` per action),
  legacy-name migration, ordering, and `KeybindingsManager.reload()`.
- `packages/coding-agent/src/modes/interactive/components/keybinding-hints.ts`
  and `interactive-mode.ts` `handleHotkeysCommand` (lines ~5243+) — `/hotkeys`
  table rendering from resolved bindings.
- `packages/coding-agent/src/cli/config-selector.ts` and
  `modes/interactive/components/config-selector.ts` — the `pi config` TUI for
  enabling/disabling package/top-level resources (extensions/skills/prompts/
  themes), grouped by user/project/package scope.
- `packages/coding-agent/src/modes/interactive/interactive-mode.ts`
  `handleReloadCommand` (lines ~4866+), `handleChangelogCommand` (~5208+),
  `getChangelogForDisplay`/`reportInstallTelemetry` (~857+), and
  `BUILTIN_SLASH_COMMANDS` in `core/slash-commands.ts`.
- `packages/coding-agent/src/core/system-prompt.ts` (`buildSystemPrompt`,
  `customPrompt` replacement vs `appendSystemPrompt`) and
  `cli/args.ts` (`--system-prompt`, `--append-system-prompt`,
  `--no-context-files`/`-nc`, `main.ts` wiring at ~547).
- `packages/coding-agent/src/config.ts` — `CONFIG_DIR_NAME` (`.pi`),
  `getAgentDir()` (`~/.pi/agent`), `VERSION`, `getChangelogPath`.
- `packages/coding-agent/src/utils/version-check.ts`,
  `utils/changelog.ts`, `core/telemetry.ts`.

Pipy current state:

- `docs/harness-spec.md` (`/settings`, `NativeThemeStore`, `PromptHistory`).
- `docs/backlog.md` Pi Gap Queue item 2 (interactive `/settings`) and
  "Current Largest Pi Feature Gaps" item 6 (settings/distribution polish).
- `src/pipy_harness/native/repl_state.py` (`NativeDefaultsStore`,
  `settings_overlay_lines`, `default_native_defaults_path`),
  `prompt_history.py` (`PromptHistoryStore` atomic owner-only write pattern),
  `themes.py`, `resources.py`, `workspace_context.py`, `chrome.py`.
- House style: `docs/session-tree.md` and `docs/extension-api.md`.

## Target Outcome / Goal

`pipy repl --agent pipy-native` (and `pipy run`) read a layered settings system
that reaches Pi-equivalent capability:

- A global settings file plus a project settings file, deep-merged with project
  precedence, lock-guarded, and migration-aware. Loading matches Pi (parse →
  migrate → cast to a typed `Settings`, with validation living in typed getters),
  not load-time JSON-schema validation; any additional manual per-field
  validation pipy adds is a pipy implementation choice, not Pi parity.
- A `keybindings.json` file with 35+ bindings (single or alternative key specs
  per action), defaults, legacy
  migration, and a `/hotkeys` table that renders the resolved bindings.
- Scoped models (`enabledModels`) for Ctrl+P-style cycling and a
  `/scoped-models` selector.
- Message-delivery (`steeringMode`, `followUpMode`) and transport (`transport`,
  `httpIdleTimeoutMs`) settings.
- Compaction, retry, and branch-summary tuning.
- System-prompt replacement (`--system-prompt`) and append
  (`--append-system-prompt`, repeatable, text-or-file) inputs.
- Resource-enablement toggles equivalent to the `pi config` TUI, plus
  context-file discovery toggles (`--no-context-files`).
- `/reload`, `/changelog`, `/hotkeys`, and version/update checks.
- Settings migration of legacy field names/shapes.

The work may land in reviewed milestones, but the objective is the full
Pi-equivalent settings/config/keybindings surface through pipy-owned Python.
The implementation is complete only when the conformance gate below passes.

Privacy note: pipy does **not** carry a "metadata-first privacy" restriction
into this track. Settings, keybindings, scoped-model lists, transport choices,
and resource-enablement state are ordinary local configuration and should reach
full Pi-equivalent capability. The only standing restriction is the normal one:
secrets/tokens (API keys, OAuth credentials) stay out of any session archive and
out of any settings file pipy writes — keep auth in the existing dedicated auth
stores, exactly as today.

## pipy Config Home (decision)

Pi uses `~/.pi/agent/settings.json` (global) and `<cwd>/.pi/settings.json`
(project), with `CONFIG_DIR_NAME = ".pi"` and `getAgentDir() = ~/.pi/agent`.

pipy already standardizes a config-home resolution chain in
`workspace_context.discover_workspace_instructions` and `extension-api.md`:
`PIPY_CONFIG_HOME` → `${XDG_CONFIG_HOME}/pipy` → `~/.config/pipy`. This track
**reuses that exact chain** rather than inventing a new root. Decision:

- Global config home (`<config>`):
  `PIPY_CONFIG_HOME` → `${XDG_CONFIG_HOME}/pipy` → `~/.config/pipy`. pipy reuses
  the single shared resolver `workspace_context.resolve_global_instruction_root`
  (so there is exactly one config root), which also probes `~/.pipy` **when that
  directory already exists** as a convenience step just ahead of
  `~/.config/pipy`; that extra step is a superset of the documented chain and is
  inert unless a `~/.pipy` directory is present.
  - Global settings: `<config>/settings.json`.
  - Keybindings: `<config>/keybindings.json`.
- Project config dir: `<cwd>/.pipy/`.
  - Project settings: `<cwd>/.pipy/settings.json`. This mirrors Pi's
    `<cwd>/.pi/settings.json` (Pi's `CONFIG_DIR_NAME = ".pi"`). pipy reads and
    writes only `.pipy/settings.json` for the project scope.

Pi reads **only** global `~/.pi/agent/settings.json` and project
`<cwd>/.pi/settings.json` for settings (`settings-manager.ts`, `config.ts`);
it does **not** read `.claude/settings.json` for settings. pipy therefore does
not read `.claude/settings.json` either — the project scope is `.pipy/` only.
Context files follow Pi's `loadContextFileFromDir` candidates:
`AGENTS.override.md`, `AGENTS.md`, `AGENTS.MD`, `CLAUDE.md`, then `CLAUDE.MD`
(see [Context and system prompt files](usage.md#context-and-system-prompt-files)).

Rationale: keeping the global root on the existing `PIPY_CONFIG_HOME` chain
avoids a second incompatible config root (the extension loader and workspace
context already use it), and `.pipy/settings.json` mirrors Pi's `.pi/settings.json`
exactly. Live runtime state that is not user configuration (native session
trees, prompt history, native defaults) stays under `~/.local/state/pipy/` as
today and is not moved into the config home.

Local-state files that already exist stay where they are and remain the
implementation for their narrow setting:

- `NativeDefaultsStore` → `~/.local/state/pipy/native-defaults.json`
  (`PIPY_NATIVE_DEFAULTS_PATH`).
- `PromptHistoryStore` → `~/.local/state/pipy/prompt-history.json`
  (`PIPY_PROMPT_HISTORY_PATH`).
- `NativeThemeStore` / `PIPY_THEME`.

These become *backed by* or *mirrored into* the settings system (see Migration),
but their on-disk runtime-state files are not the config home.

## Global vs Project settings.json — Discovery, Precedence, Schema

### Discovery and precedence

Pi's `FileSettingsStorage` resolves:

- global = `join(agentDir, "settings.json")`
- project = `join(cwd, CONFIG_DIR_NAME, "settings.json")`

and `SettingsManager` deep-merges global as base, project as overrides, with
`deepMergeSettings`. Note the precise (shallow) merge depth: `deepMergeSettings`
merges only **one level** of top-level nested objects — for a top-level key
whose value is a plain object in both layers, the two objects are shallow-merged
key-by-key (`{ ...base[key], ...override[key] }`); it does **not** recurse
further. So a deeper nested object such as `retry.provider` is replaced
**wholesale** by the higher-precedence layer, not recursively merged. Top-level
primitives and arrays are also replaced wholesale, except for the modifier-list
merge of [`defaultTools`](#default-tool-selection). pipy retains this one-level
object merge:

Effective settings = deep-merge(
  global `<config>/settings.json`,
  then project `<cwd>/.pipy/settings.json`,
), where the project layer overrides the global, top-level nested objects are
shallow-merged one level (e.g. `compaction`, `retry`, `terminal`), and deeper
nested objects (e.g. `retry.provider`), top-level scalars, and arrays are
replaced wholesale (with the `defaultTools` exception above). CLI flags (`--system-prompt`, `--no-context-files`, etc.)
and process env apply as a final override layer on top of the merged file
settings (Pi's `applyOverrides`).

Pi does **not** run full JSON-schema validation on load. Parsed JSON is run
through `migrateSettings` and cast to the `Settings` TypeScript interface;
validation lives in individual getters (e.g. `getHttpIdleTimeoutMs` rejects
invalid values at read time). pipy mirrors the load behavior (parse → migrate →
typed accessors). pipy **may** additionally add its own manual per-field
validation in the loader/getters; that is a pipy implementation choice, not Pi
parity, and must still accept and round-trip unknown keys.

Missing files do not fail (treated as `{}`). A file that fails to parse is
recorded as a per-scope load error, the scope falls back to `{}`, and pipy must
surface a safe diagnostic without crashing — matching Pi's
`tryLoadFromStorage`/`drainErrors`. A scope with a load error must not be
written back over (Pi guards `save` / `saveProjectSettings` against load
errors).

### Writes

- pipy writes global fields to `<config>/settings.json` and project fields to
  `<cwd>/.pipy/settings.json`.
- Writes are field-scoped and lock-guarded: only fields modified during the
  session are merged into the current on-disk file, preserving
  unknown/forward-compatible keys and concurrently-written fields. This mirrors
  Pi's `modifiedFields` / `modifiedNestedFields` tracking and
  `persistScopedSettings` (re-read current file under lock, merge only modified
  fields/nested keys, re-serialize). Pi guards writes with `proper-lockfile`
  (retrying ~10× with ~20ms backoff on `ELOCKED`); it does **not** use an
  atomic temp-rename or `chmod 0600` for `settings.json`.
- pipy adds no locking dependency, so it implements the lock with a sidecar lock file plus
  bounded retry. pipy **may additionally choose** atomic temp-sibling-write +
  `chmod 0600` owner-private replacement, reusing the
  `PromptHistoryStore`/`NativeDefaultsStore` pattern — this is a pipy hardening
  decision, not Pi parity. Lock acquisition must be best-effort and must never
  deadlock a non-interactive run.
- JSON is pretty-printed (2-space) for human editing, matching Pi.

### Schema

Target settings keys (Pi `Settings` interface; pipy uses snake- or
camel-compatible keys — accept Pi's camelCase on read for `.pipy` parity, and
pick one canonical casing for pipy writes, documented in the implementation).
All optional; defaults shown:

Top-level scalars:

- `lastChangelogVersion?: string`
- `defaultProvider?: string`, `defaultModel?: string`
- `defaultThinkingLevel?: "off"|"minimal"|"low"|"medium"|"high"|"xhigh"`
- `transport?: "auto"|"sse"|"websocket"` (default `"auto"`)
- `steeringMode?: "all"|"one-at-a-time"` (default `"one-at-a-time"`)
- `followUpMode?: "all"|"one-at-a-time"` (default `"one-at-a-time"`)
- `theme?: string` — the active theme. Selected interactively from the
  `/settings` dialog (a theme row + picker, matching Pi — there is no `/theme`
  command, removed outright in the 2026-06-20 cleanup); the chosen theme persists
  through settings (the source of truth) and the `NativeThemeStore`, and resolves
  per render via `PIPY_THEME` (env override > store > default). The
  `--theme`/`--no-themes` load flags are unchanged.
- `hideThinkingBlock?: boolean` (default false)
- `shellPath?: string`, `shellCommandPrefix?: string`,
  `npmCommand?: string[]` (pipy: rename/remap to a Python-relevant equivalent or
  keep inert; document the decision — pipy has no npm install path today)
- `quietStartup?: boolean | "header"` (default false) — `true` suppresses
  startup/resource chrome; `"header"` keeps the version and key hints and hides
  the remaining startup details. The per-run `--verbose` CLI flag forces that chrome for the
  current process without changing the saved setting.
- `collapseChangelog?: boolean` (default false)
- `enableInstallTelemetry?: boolean` (Pi default true; **pipy default false** —
  see Version/Update Checks)
- `packages?: PackageSource[]`, `extensions?: string[]`, `skills?: string[]`,
  `prompts?: string[]`, `themes?: string[]` (resource paths/sources)
- `enableSkillCommands?: boolean` (default true)
- `enabledModels?: string[]` (scoped-model patterns)
- `doubleEscapeAction?: "fork"|"tree"|"none"` (default `"tree"`)
- `treeFilterMode?: "default"|"no-tools"|"user-only"|"labeled-only"|"all"`
- `editorPaddingX?: number` (0..3, default 0)
- `autocompleteMaxVisible?: number` (3..20, default 5)
- `showHardwareCursor?: boolean` (default from `PI_HARDWARE_CURSOR` →
  pipy `PIPY_HARDWARE_CURSOR`)
- `sessionDir?: string`
- `httpIdleTimeoutMs?: number` (integer ms; 0 disables; default 300000)
- `websocketConnectTimeoutMs?: number` (integer ms; 0 disables; default 15000)

Nested objects (top-level keys are shallow-merged one level; deeper objects such
as `retry.provider` are replaced wholesale):

- `compaction?: { enabled?: boolean=true; reserveTokens?: number=16384;
  keepRecentTokens?: number=20000; contextWindow?: positive integer }`
- `branchSummary?: { reserveTokens?: number=16384; skipPrompt?: boolean=false }`
- `retry?: { enabled?: boolean=true; maxRetries?: number=3;
  baseDelayMs?: number=2000; provider?: { timeoutMs?; maxRetries?;
  maxRetryDelayMs?: number=60000 } }`
- `terminal?: { showImages?: boolean=true; imageWidthCells?: number=60;
  clearOnShrink?: boolean (env `PIPY_CLEAR_ON_SHRINK`=1); showTerminalProgress?:
  boolean=false }`; `showImages` and `imageWidthCells` decide whether and how
  wide tool-result images are drawn, see
  [images in tool results](tui-workflow.md#images-in-tool-results)
- `images?: { autoResize?: boolean=true; blockImages?: boolean=false }`
  (`autoResize` applies to tool result images, `blockImages` also to the
  `@image` attachments of the user's turn, see
  [providers](providers.md#size-of-tool-result-images-and-images-settings))
- `thinkingBudgets?: { minimal?; low?; medium?; high? }`
- `markdown?: { codeBlockIndent?: string="  " }`
- `warnings?: { anthropicExtraUsage?: boolean=true }`

`PackageSource` = a string (load all resources from the source) or
`{ source: string; extensions?: string[]; skills?: string[]; prompts?: string[];
themes?: string[] }` to filter which resources load.

pipy may stage which keys are *honored* (e.g. `npmCommand` is inert until a
package story exists), but the loader must **accept and round-trip** unknown and
not-yet-honored keys without dropping them, so forward/Pi-written config is
preserved. The getter/setter surface should mirror Pi's typed accessors
(`get_compaction_enabled`, `set_theme`, etc.) so callers do not reach into raw
dicts.

## Project trust (complete runtime track shipped)

Project-local settings and resources are now gated by the first runtime slice
of the reviewed
[project-trust design](specs/2026-07-15-project-trust-design.md)
for the final runtime cwd before `.pipy/settings.json` is read. Decisions use a
closest-ancestor boolean entry in global `<config>/trust.json` (read past a
leading UTF-8 byte order mark, as Pi's `stripBom` does); global-only
`defaultProjectTrust: "ask"|"always"|"never"` (default `"ask"`); and per-run
`--approve`/`--no-approve` override without persistence. An untrusted settings
manager exposes an empty project scope and refuses project writes while global,
base-default, and CLI/env layers remain usable.

Protected project defaults are `.pipy/settings.json`, extensions, skills,
templates, commands, `SYSTEM.md`, `APPEND_SYSTEM.md`, and `mcp.json` (the
project's [MCP servers](mcp.md#configure-servers), which start processes). Standalone
`.pipy/themes` is not a discovery source today; project-package themes are gated
through project settings. Global
resources and packages plus explicit `--extension`, `--skill`,
`--prompt-template`, `--theme`, and system-prompt inputs remain available while
untrusted; context-file discovery (`AGENTS.md`, `CLAUDE.md`, ...) is explicitly
exempt. Project `.agents/skills` in the cwd or any parent directory also needs
trust (Pi `hasTrustRequiringProjectResources`); `~/.agents/skills` does not.
Trust is an input-loading guard, not a sandbox: trusted resources and the model's
tools still run with the pipy process's permissions.

An unresolved `ask` decision fails closed in non-UI modes without reading stdin
or writing a trust prompt to stdout/stderr. An interactive TTY instead opens the
five-choice startup selector for current-folder, parent-folder, session-only, or
decline decisions. `/trust` shows the saved exact/inherited decision and current
run state, persists a decision for the next restart, and never hot-loads or
unloads resources. If a trusted run started with no protected inputs and the
user later creates one, an explicit `/reload` saves exact trust only under the
reviewed no-saved-decision guards before the next restart can surprise-prompt.

The Phase 3.1d.4a ownership cut classifies only exact, payload-free `/trust`
through the headless typed command kernel; concrete store and TUI effects remain
in product composition. Captured runs emit the sanitized interactive-TUI
requirement without reading the store or stdin. Live runs preserve saved-entry
read, selector, atomic selected-option write, restart-required notice, and
standard-footer order. Cancel writes nothing. Read failure stops before the
selector/write, write failure stops before the success notice, and both retain
a sanitized notice before the footer. The current run's `project_trusted` value
is never changed by `/trust`; queued/RPC command-shaped content remains provider-
visible. This ownership-only cut does not change `/settings`, export/import/
share, `/reload`, resource/extension precedence, or public/persistence formats.

The Phase 3.1d.4b ownership cut classifies only exact, payload-free
`/settings` as the typed `SETTINGS` action. Outer trimming, the submitted user
bubble, and non-empty queued/RPC bypass remain composition policy. Live runs
continue through `_drive_settings_dialog`, preserving cancel, in-place toggles,
and in-place `cycle_thinking`, which rebuilds the current rows and may append
one private `thinking_level_change` entry without entering the outer close/
subflow/reopen loop. Model, login/logout auth, scoped-model, theme, and default-
project-trust actions retain nested close/subflow/reopen behavior, including
selector cancellation returning to the dialog; interactive OAuth retains
cooked-mode suspension. Captured runs continue emitting the safe
`_settings_overlay_lines` status view. One standard footer follows only after
the surface closes; partial local effects and fatal pre-footer cutoffs are
unchanged. The command runs no provider or tool turn.

The command itself writes no native-product entry, although the existing in-place
thinking-level action may append a private `thinking_level_change`. Prompt-
history bodies remain in `PromptHistoryStore`, auth material remains in the
terminal and dedicated auth store, and ordinary non-secret preferences remain
in settings; none crosses into the metadata-only workflow archive. The late
imperative `/settings` branch is removed by the ownership cut, but the dialog
and overlay stay in product/UI composition until Phase 4.

**Known pre-existing prompt-history mismatch:** this document describes
`promptHistory.enabled` as the `/settings` toggle's source of truth, but the
current dialog toggles `PromptHistoryStore.enabled` directly and does not write
the setting. Startup only promotes a true `promptHistory.enabled` value into
the store; false does not disable a store that is already enabled. Phase
3.1d.4b records and preserves this behavior rather than correcting it. Any
reconciliation requires a dedicated behavior slice with startup, toggle,
restart, local-store, settings-precedence, and privacy coverage.

`/settings` exposes the global `Ask`/`Trust`/`Do not trust` fallback. Package and
resource-config management commands accept command-local
`--approve`/`--no-approve`; untrusted list/config views omit project entries,
global writes remain available, and local writes fail before mutation. Extension
decision/read APIs also ship: pre-trust global/CLI handlers run before saved and
default fallbacks, and normal contexts expose read-only
`is_project_trusted()`/`isProjectTrusted()` callbacks. See the ordered
[implementation plan](specs/2026-07-15-project-trust-implementation-plan.md).

## Keybindings.json — Schema, Bindings, Defaults, `/hotkeys`

### Schema

`keybindings.json` lives at `<config>/keybindings.json`. It is a flat JSON
object mapping an action id to either a single key spec or an array of
**alternative** key specs, exactly like Pi's `KeybindingsConfig`:

```json
{
  "app.model.cycleForward": "ctrl+p",
  "app.tree.foldOrUp": ["ctrl+left", "alt+left"],
  "app.session.new": []
}
```

Pi does **not** use multi-stroke chords (no "press X then Y" sequences). A key
spec is a single `+`-joined combination of modifiers (`ctrl`, `shift`, `alt`)
plus one key (`escape`, `enter`, `tab`, `up`, `left`, a letter, etc.). An array
value lists **alternative** specs that each trigger the same action (e.g.
`["ctrl+left","alt+left"]` means either combination fires `app.tree.foldOrUp`).
`[]` means the action is intentionally unbound by default. User bindings
override the built-in default for that action; unspecified actions keep their
defaults.

### Defaults (35+ app bindings)

pipy ships the same default app-binding table Pi defines in
`keybindings.ts` `KEYBINDINGS`, layered on the editor/select/input base
(`TUI_KEYBINDINGS` equivalent). The app bindings and their defaults:

- `app.interrupt` = `escape` — cancel/abort
- `app.clear` = `ctrl+c` — clear editor
- `app.exit` = `ctrl+d` — exit when editor empty
- `app.suspend` = `ctrl+z` (none on Windows) — suspend to background
- `app.thinking.cycle` = `shift+tab` — cycle thinking level
- `app.thinking.save` = `ctrl+s` — in the `/thinking` selector, save the
  highlighted level as `defaultThinkingLevel`
- `app.model.cycleForward` = `ctrl+p` — next model
- `app.model.cycleBackward` = `shift+ctrl+p` — previous model
- `app.model.select` = `ctrl+l` — open model selector
- `app.tools.expand` = `ctrl+o` — toggle tool output
- `app.thinking.toggle` = `ctrl+t` — toggle thinking blocks
- `app.session.toggleNamedFilter` = `ctrl+n`
- `app.editor.external` = `ctrl+g` — open external editor
- `app.message.copy` = `ctrl+x` — on the MCP sign-in screen, copy the
  sign-in URL (Pi also copies the last assistant message with it)
- `app.message.followUp` = `alt+enter` — queue follow-up
- `app.message.dequeue` = `alt+up` — restore queued messages
- `app.clipboard.pasteImage` = `ctrl+v` (`alt+v` on Windows)
- `app.session.new` = `[]`, `app.session.tree` = `[]`,
  `app.session.fork` = `[]`, `app.session.resume` = `[]`
- `app.tree.foldOrUp` = `["ctrl+left","alt+left"]`
- `app.tree.unfoldOrDown` = `["ctrl+right","alt+right"]`
- `app.tree.editLabel` = `shift+l`
- `app.tree.toggleLabelTimestamp` = `shift+t`
- `app.session.togglePath` = `ctrl+p`
- `app.session.toggleSort` = `ctrl+s`
- `app.session.rename` = `ctrl+r`
- `app.session.delete` = `ctrl+d`
- `app.session.deleteNoninvasive` = `ctrl+backspace`
- `app.models.save` = `ctrl+s`, `app.models.enableAll` = `ctrl+a`,
  `app.models.clearAll` = `ctrl+x`, `app.models.toggleProvider` = `ctrl+p`,
  `app.models.reorderUp` = `alt+up`, `app.models.reorderDown` = `alt+down`
- `app.tree.filter.default` = `ctrl+d`, `.noTools` = `ctrl+t`,
  `.userOnly` = `ctrl+u`, `.labeledOnly` = `ctrl+l`, `.all` = `ctrl+a`,
  `.cycleForward` = `ctrl+o`, `.cycleBackward` = `shift+ctrl+o`

Several bindings deliberately reuse the same key spec (e.g. `ctrl+p`) because
they are scoped to different active contexts (editor vs tree selector vs model
selector vs session picker). The keybinding manager must be context-scoped, not
a single global table — matching Pi, where the same key spec resolves to
different actions per focused component.

pipy may bind only the actions for the surfaces it has implemented (its product
TUI already implements a subset). The full table is the target; an action whose
surface does not exist yet should still be present with its default so that
`/hotkeys` and future surfaces are consistent, even if pressing it is currently
a no-op.

### Migration and ordering

On load, pipy migrates legacy flat names to the namespaced names (Pi's
`KEYBINDING_NAME_MIGRATIONS`, e.g. `cursorUp` → `tui.editor.cursorUp`,
`newSession` → `app.session.new`). If both the legacy and new name exist, the
new name wins and the legacy is dropped. The resolved config is re-ordered to
match the canonical `KEYBINDINGS` key order, with unknown extras appended
sorted. This name-migration and re-ordering is applied **in memory only**; Pi
does not write the migrated/reordered result back to `keybindings.json`, and
neither should pipy. A malformed `keybindings.json` (parse error or non-object)
loads as `{}` and falls back to the built-in defaults without crashing,
matching `loadRawConfig` returning `undefined`. On `/reload`, a now-malformed
file likewise loads as `{}` and falls back to defaults — it does not keep the
previously-loaded user bindings.

### `/hotkeys`

`/hotkeys` renders a grouped table (Navigation / Editing / Other / App) built
from the **resolved** bindings, so user overrides are reflected. Pi groups
editor navigation, editing, and app actions and prints display strings via a
`keyDisplayText` helper (e.g. `Ctrl+P`, `Shift+Tab`). pipy reproduces the same
grouped table for the actions it supports, sourced from the live keybinding
manager (never a hardcoded string). The command runs no provider turn.

## Scoped Models

`enabledModels: string[]` holds model patterns (same format as a future
`--models` CLI flag) that constrain the Ctrl+P cycle set. Pi exposes a
`/scoped-models` selector (`ScopedModelsSelectorComponent`) with bindings
`app.models.save`/`enableAll`/`clearAll`/`toggleProvider`/`reorderUp`/
`reorderDown` to choose and order the cycling set; `session.scopedModels` then
drives both the startup banner ("scoped models: …") and the
`app.model.cycleForward`/`cycleBackward` behavior. When no scoped models are
set, cycling uses the full available catalog.

pipy target: persist `enabledModels` in settings (global by default; project
override allowed), expose a `/scoped-models` selector built from
`NativeReplProviderState.model_options()` (reusing the existing availability +
tool-call gating), and have `app.model.cycleForward`/`cycleBackward` cycle the
scoped set (or full catalog when empty). Selection runs no provider turn; a
successful change rebinds the live provider exactly like the existing `/model`
selector.

Shipped: the tool-loop `/scoped-models` command views the patterns and the
resolved cycle set (bare), sets them (`/scoped-models <pattern>…`, persisted to
settings), clears them (`/scoped-models clear`), and cycles
(`/scoped-models next` / `prev`). The pattern→reference match is exact or an
fnmatch glob (`openai/*`); see `pipy_harness.native.scoped_models`. The default
`app.model.cycleForward` binding (Ctrl+P) cycles forward live in the product
TUI through the same `select_model` rebind boundary (no provider turn);
backward cycling is available via `/scoped-models prev` (most terminals cannot
send a distinct `shift+ctrl+p`). The `--models <patterns>` CLI flag applies as a
final override of `enabledModels` for the session (CLI wins over the settings
file), constraining the scoped set / Ctrl+P cycle; an optional per-pattern
`:level` suffix is parsed but not yet applied as an initial preference.

Architecture ownership note (2026-07-20): `/scoped-models` classification now
uses the exact typed coding-command outcome kernel and its usage-aware footer
policy. The product composition layer still resolves available references,
opens the selector, calls `SettingsManager.set_enabled_models`, handles
write-error diagnostics, cycles through the shared model-selection adapter, and
renders the footer. The ownership extraction does not change settings schema,
precedence, persistence, or model-cycle behavior.

## Message Delivery and Transport

- `steeringMode` (`all` | `one-at-a-time`): how queued steering messages are
  delivered during an active turn. Default `one-at-a-time`. Migrated from the
  legacy `queueMode` key (Pi `migrateSettings`).
- `followUpMode` (`all` | `one-at-a-time`): how queued follow-up messages
  (`app.message.followUp` / `app.message.dequeue`) are delivered. Default
  `one-at-a-time`.
- `transport` (`auto` | `sse` | `websocket`): provider transport selection.
  Default `auto`. Migrated from a legacy `websockets: boolean`
  (`true`→`websocket`, `false`→`sse`).
- `httpIdleTimeoutMs`: HTTP header/body idle timeout in integer ms; unset
  resolves to 300000 (five minutes), `0` disables it, and invalid values raise a
  clear error (Pi `getHttpIdleTimeoutMs`). The OpenAI-Codex SSE adapter applies
  it to header wait and between-read socket idleness, not total turn duration.
- `retry.provider.timeoutMs`: optional OpenAI-Codex provider override with the
  same units/validation; it wins over `httpIdleTimeoutMs`. A disabled zero is
  converted to Python `None`, never passed to `urllib` as non-blocking mode.
- `websocketConnectTimeoutMs`: WebSocket open-handshake timeout in integer ms;
  unset resolves to 15000 and `0` disables it. OpenAI-Codex applies it when
  `transport` selects WebSocket or `auto` starts on WebSocket.

pipy honors these where its runtime has the matching surface. Where pipy has no
matching surface yet (e.g. queued steering during a turn — backlog notes
steering/follow-up queuing is still open), the setting must be accepted,
round-tripped, and reported by `/settings`, even if currently inert, so config
is forward-compatible and Pi-written files do not lose data.

## Compaction, Retry, and Branch-Summary Settings

- Compaction: `compaction.enabled` (default true), `reserveTokens` (16384),
  `keepRecentTokens` (20000), and optional pipy-only `contextWindow`. Enabled gates
  automatic summaries; the nonnegative integer reserve is an estimated output
  allowance, not an adapter output cap. A positive integer ceiling applies to the
  selected model and combines with its declared window using the minimum. Unknown
  limits without a ceiling keep legacy count/byte triggering. `keepRecentTokens`
  is what a durable session keeps; in a legacy one it is inactive: known-pressure cuts retain the latest whole group, while
  manual/unknown-limit cuts retain two groups. See [Compaction](compaction.md) for
  durable-origin refusal, one-attempt preflight and recovery.

  `capture_compaction_budget_settings()` reads one effective enabled/reserve/ceiling
  snapshot under the existing settings guard, shared with the coding-state capture.
  Catalog resolution runs after unlock using captured binding labels. Absent reserve
  and ceiling use `16384` and unknown; configured nulls, booleans, strings, fractions,
  negative reserve and nonpositive ceilings raise fixed key-specific errors. A
  non-object compaction policy is invalid too. Invalid policy and a reserve leaving
  no input allowance produce recoverable refusal; `/settings` remains usable with
  a bounded invalid notice. No arbitrary values enter those notices. Existing
  settings layers, trust, reload and broad accessors keep their ownership.
- Retry: `retry.enabled` (true), `maxRetries` (3), `baseDelayMs` (2000,
  exponential backoff 2s/4s/8s), and `retry.provider.{timeoutMs, maxRetries,
  maxRetryDelayMs(60000)}`. These feed pipy's retry policy
  (`pipy_harness.native.retry`). Each ordinary product request captures the
  resolved policy once. Ordinary requests to every provider, and
  semantic-compaction summaries and `/tree` branch summaries using prepared
  OpenAI-Codex execution, use it for bounded logical attempts and retry when
  Pi's classifier treats the failure as transient, also after partial output
  (see [Retries](providers.md#retries)). Settings
  changes during backoff affect the next request, not the active retry sequence.
  Migrated legacy `retry.maxDelayMs` →
  `retry.provider.maxRetryDelayMs` (Pi `migrateSettings`).
- Branch summary: `branchSummary.reserveTokens` (16384), `skipPrompt` (false).
  Related to the `/tree` branch-summary flow in `session-tree.md`.

### Current honoring status (shipped)

These keys are all accepted, round-tripped, and reported by `/settings`. What is
actively *honored* today vs. accepted-and-reported-but-inert (because pipy's
runtime has no matching surface yet) is:

- **Honored:**
  - `httpIdleTimeoutMs` and `retry.provider.timeoutMs` — resolve the
    OpenAI-Codex header/body idle policy (300000 ms default, `0` disabled).
  - `retry.{enabled,maxRetries,baseDelayMs}` and
    `retry.provider.{maxRetries,maxRetryDelayMs}` — mapped onto the provider
    `RetryPolicy` via `settings.retry_policy_from_settings` and captured for each
    ordinary product request, semantic-compaction summary operation, and `/tree`
    branch-summary operation. CLI startup also installs the resolved policy on
    the standalone OpenAI-Codex provider for callers outside those product-owned
    request paths. Provider
    `maxRetries` wins when it is a valid integer and otherwise inherits the
    global value; n → `max_attempts = n + 1`; ms→s; `enabled=false` → a single
    attempt; values are clamped to 1–10 attempts and the `RetryPolicy` delay
    bounds. The prepared OpenAI-Codex capability reuses one body/header
    preparation across logical attempts. Bounded `retry-after-ms` and
    `Retry-After` can raise (never bypass) the captured delay cap. Retry lifecycle
    event `attempt` and `maxAttempts` count reissues and exclude the initial
    attempt; provider metadata counts total logical attempts including it.
    Providers without the prepared capability are retried by calling them again
    with the same request (DF1-F4, Pi's agent-level retry); ordinary turn
    retries use no jitter, so the announced delay is `baseDelayMs * 2^(n-1)`.
  - `compaction.enabled` — gates automatic semantic generation; `/compact` remains
    available regardless, and known oversized ordinary requests still refuse.
  - `compaction.reserveTokens` and pipy-only `compaction.contextWindow` — estimate
    the ordinary and auxiliary request allowance. Known limits replace the legacy
    trigger; final frozen request admission runs after ordinary hooks exactly once.
  - `transport` and `websocketConnectTimeoutMs` — honored by OpenAI-Codex for
    `auto|sse|websocket`, including the 15000 ms default WebSocket open timeout,
    `0` disabled semantics, WS-first `auto`/`websocket`, and Pi-shaped pre-event
    SSE fallback. Providers without a multi-transport surface still preserve and
    report these settings without using them.
  - `codemode.mode` and `codemode.inlineBudget` — the `codemode` tool's
    description and, with `only`, the tool declarations a request carries.
- **Accepted + round-tripped + reported, currently inert** (no matching pipy
  surface; preserved so Pi-written/forward config survives):
  - `compaction.keepRecentTokens` in legacy JSONL sessions — whole-group
    retention remains fixed there rather than choosing a token-target suffix.
  - `branchSummary.reserveTokens` / `skipPrompt` — the `/tree` branch-summary
    attaches parent summaries by a different mechanism than a token reserve.
  - `steeringMode` / `followUpMode` (no in-turn steering/follow-up queue yet —
    see backlog).
  These are surfaced by `/settings` so the user can see the effective value.

## System-Prompt Replace/Append Files

CLI inputs (Pi `cli/args.ts` + `core/resource-loader.ts` `resolvePromptInput`
+ `system-prompt.ts`). Pi resolves both flags through `resolvePromptInput`,
which treats the value as a **file path when it names an existing file**
(reading its contents) and otherwise as literal text:

- `--system-prompt <text-or-file>`: replaces the default system prompt entirely
  (Pi `buildSystemPrompt` `customPrompt` branch). The value is text **or a file
  path** (resolved by `resolvePromptInput`). Project context files and the
  skills section are still appended after the custom prompt, and the date/cwd
  footer is still added last.
- `--append-system-prompt <text-or-file>`: appends to the system prompt.
  Repeatable (accumulates into a list, joined). Each value is text **or a file
  path** (resolved by `resolvePromptInput`). The appended section is added after
  the base/custom prompt and before context files.

Auto system-prompt file discovery (Pi `resource-loader.ts`), independent of the
flags — pipy mirrors these with its `.pipy/`/config-home equivalents:

- Replace files: project `.pi/SYSTEM.md`, then global `~/.pi/agent/SYSTEM.md`.
  pipy equivalents: `.pipy/SYSTEM.md` (project) and `<config>/SYSTEM.md`
  (global). When present, these replace the default system prompt the same way
  `--system-prompt` does.
- Append files: project `.pi/APPEND_SYSTEM.md`, then global
  `~/.pi/agent/APPEND_SYSTEM.md`. pipy equivalents: `.pipy/APPEND_SYSTEM.md`
  and `<config>/APPEND_SYSTEM.md`. When present, these append to the system
  prompt the same way `--append-system-prompt` does.

Read behavior matches Pi exactly: reads are **unbounded** (`readFileSync` —
there is no byte cap on these inputs). If a value names an existing file that
**cannot be read**, Pi warns and **falls back to treating the literal input
string as the prompt text** (it does not fail closed). pipy mirrors this
warn-and-fall-back-to-literal behavior; it does not impose the context-file byte
caps on these inputs.

These compose with the existing `workspace_context` discovery: replace/append
is applied, then `<project_context>` instruction blocks, then skills, then
date/cwd. pipy records only safe metadata about which system-prompt inputs were
used (source label, sha256, byte length), never the prompt body, consistent with
the existing `workspace_instruction_files` metadata posture (this is the one
place the secrets-and-bodies-out rule keeps applying, because system-prompt text
can carry project content).

## Resource Enablement Toggles and `pi config` Equivalent

Pi's `pi config` opens a TUI (`config-selector.ts`) that lists every discovered
resource grouped by origin and scope:

- groups: `User (~/.pi/agent/)`, `Project (.pi/)`, package sources, and
  settings-declared paths;
- resource types per group: Extensions, Skills, Prompts, Themes;
- each row is an enable/disable toggle. Disabling does **not** remove the
  resource path from the settings array. Pi instead writes enable/disable
  **pattern entries** into the relevant settings array — a `-pattern` entry to
  disable a resource and a `+pattern` entry to (re-)enable one — and uses the
  per-source filter fields on a `PackageSource` object for package resources.
  The original discovered paths remain; the `-`/`+` patterns and package
  filters control what is actually loaded.

pipy target:

- A `pipy config` CLI subcommand (and/or a `/config` slash surface) that lists
  pipy's discoverable resources — the bounded Markdown skills (`.pipy/skills`),
  prompt templates (`.pipy/templates`), custom commands (`.pipy/commands`),
  themes, and (once the extension loader lands) extensions/packages — grouped by
  user/project/package scope, with enable/disable toggles.
- Enablement is persisted by writing `-pattern` / `+pattern` entries into the
  relevant settings arrays (`skills`, `prompts`, `themes`, `extensions`) and
  per-source filters on `packages` `PackageSource` objects — mirroring Pi rather
  than deleting discovered paths — at the chosen scope (global or project). The
  existing `pipy_harness.native.resources` loader applies those enable/disable
  patterns and package filters when deciding what to register.
- `enableSkillCommands` (default true) gates listing skills as
  `/skill:<name>` commands in the slash menu. As in Pi, it only hides them: a
  typed `/skill:<name>` still runs and the skills stay in the system prompt.
  (Prompt templates are invokable as their own `/<template-name>` commands.)
  pipy's own system-prompt skill advertisement is wired: when the `read` tool
  (or else `bash`) is active, discovered skills are advertised in the tool-loop system prompt as
  `<available_skills>` entries (per-skill name, description, and absolute
  location, matching Pi's `formatSkillsForPrompt`), and the model loads a skill
  body on demand via the `read` tool, which opens any path (READ2).
- A non-interactive form (flags / `--json`) so the conformance gate can assert
  enable/disable without a TTY.

The first milestone may implement the persisted toggles + non-interactive form
and defer the full interactive TUI selector, as long as the same settings keys
drive what `resources.py` loads.

Shipped: the non-interactive `pipy config` subcommand is implemented.
`pipy config list [--json] [--cwd PATH]` reports the discovered skills/prompts
and their resolved enabled state; `pipy config enable|disable <skill|prompt|
theme|extension> <name> [--scope global|project]` writes a `+name`/`-name` entry
into the relevant settings array (via
`pipy_harness.native.resource_enablement`), never removing the discovered path.
For the built-in extensions, `pipy config enable|disable builtin <name>`
writes `+builtin:<name>`/`-builtin:<name>`, and `pipy config inherit builtin
<name>` removes the project's entries that name it, so the user settings
decide again (Pi's inherit state; see
[turning MCP off](mcp.md#turning-mcp-off)).
`WorkspaceResources.with_enablement` applies those directives at session startup
so a disabled skill/prompt is dropped from what is registered (last matching
directive wins; bare source-path entries are ignored for enablement and remain
for the extension/distribution track). `enableSkillCommands=false` hides the
`/skill:<name>` menu entries. The interactive `pi config`-style TUI selector and
package/`PackageSource` per-source filters remain on the extension/distribution
track.

## Context-File Discovery Toggles

- `--no-context-files` / `-nc`: disable `AGENTS.md` / `CLAUDE.md` discovery and
  loading for the run (Pi `args.ts` → `main.ts` `noContextFiles`). pipy wires
  this into `workspace_context.discover_workspace_instructions` so no instruction
  files are read, none are injected into the system prompt, and no
  `workspace_instruction_files` metadata is recorded for the run.
- A persisted settings equivalent may be added later
  (`contextFiles.enabled`), but the CLI flag is the parity-required surface.

## `/reload`

`/reload` reloads keybindings, extensions, skills, prompts, and themes without
restarting (Pi `handleReloadCommand`). Target behavior:

- Refuse while a provider turn is streaming or a compaction is running; show a
  safe warning and no-op.
- Show a transient "Reloading …" indicator in the live region.
- Re-read settings (both scopes, re-running migration and deep-merge),
  re-read `keybindings.json` (`KeybindingsManager.reload()` equivalent), re-run
  resource discovery (`resources.py`), re-resolve the theme, and re-apply
  derived UI settings (editor padding, autocomplete max-visible, hardware
  cursor, clear-on-shrink, HTTP idle timeout).
- On a settings or theme load error, surface a safe diagnostic and keep the
  prior good state for that scope; do not crash. Keybindings are different: a
  malformed `keybindings.json` reloads as `{}` and falls back to the built-in
  defaults (it does not retain the previously-loaded user bindings), matching
  Pi's `KeybindingsManager.reload()` → `loadFromFile` behavior.
- Run no provider turn. After reload, re-print the loaded-resources banner
  (honoring `quietStartup`) and report "Reloaded …".

Shipped: `/reload` is implemented in the product tool-loop REPL path. (The
no-tool REPL was retired in the 2026-06-20 top-level CLI cleanup; there is now
one product REPL.)
It re-reads settings (both scopes, re-migrating + deep-merging), reloads
`keybindings.json` (malformed → built-in defaults, not the prior bindings),
re-runs resource discovery and re-applies the enablement directives, re-applies
the edited theme (settings is source of truth over the persisted store, so the
resolved theme is re-injected into `PIPY_THEME`), and (tool-loop) re-applies the
derived UI setting `autocompleteMaxVisible` plus the refreshed command menu. A
settings scope that became malformed keeps its prior good state and emits a
"kept prior <scope> settings" diagnostic. It runs no provider turn, re-prints
the startup banner honoring `quietStartup`, and reports "reloaded settings,
keybindings, and resources." `/reload` is dispatched between turns at the input
prompt, so no provider turn or compaction is ever in flight when it runs; the
editor-padding / hardware-cursor / clear-on-shrink / HTTP-idle-timeout settings
listed above are re-read from settings on the next use but have no live
re-application surface yet (they are accepted + reported, per the honoring-status
note in the Compaction/Retry section).

An accepted `/reload` also closes the MCP servers and starts the ones that
`mcp.json` and the `builtin:mcp` entry name now; see
[Reloading](mcp.md#reloading).

## `/changelog`

`/changelog` prints the full changelog (Pi `handleChangelogCommand` reads
`getChangelogPath()` → `parseChangelog`). The package `CHANGELOG.md` is parsed
newest-first, but `handleChangelogCommand` calls `allEntries.reverse()` before
rendering, so the **explicit `/changelog` command displays entries
oldest-first** as Markdown under a "What's New" header. (This differs from the
startup auto-display below, which shows only the new entries.) pipy ships a
`CHANGELOG.md` in the package and renders the command the same way
(oldest-first), runs no provider turn, and works in the captured-stream fallback
(plain text). Startup behavior (Pi `getChangelogForDisplay`):

- On a fresh session (no prior messages), compare `lastChangelogVersion` against
  the current pipy `VERSION`. On first run, record the version and show nothing.
  On a version bump, show the new entries since `lastChangelogVersion` and update
  the stored version. Skip entirely for resumed/continued sessions.
- `collapseChangelog`: show a condensed "Updated to vX. Use /changelog for full"
  line instead of the full new entries.
- `lastChangelogVersion` is stored in global settings (Pi
  `setLastChangelogVersion`).

Shipped: `pipy_harness.native.changelog` parses the repo/package `CHANGELOG.md`
(`read_changelog_entries`), `/changelog` renders it oldest-first under "What's
New" in both REPL paths (no provider turn, plain-text in the captured-stream
fallback), and `changelog_startup` implements the startup display — nothing on
first run (records `lastChangelogVersion`) or resumed sessions, the new entries
on a version bump, or a condensed "Updated to vX. Use /changelog…" line under
`collapseChangelog`. The stored version uses the package version from
`pipy_version()`.

## Version/Update Checks

Pi performs a best-effort version check (`utils/version-check.ts`, skipped under
`PI_SKIP_VERSION_CHECK`/`PI_OFFLINE`) and an anonymous install/update ping
(`reportInstallTelemetry` → `https://pi.dev/api/report-install`, gated on
`enableInstallTelemetry` default true and `PI_OFFLINE`).

pipy target (privacy-respecting by default):

- A `--version` / `pipy --version` surface that prints the pipy `VERSION`.
- An **opt-in** update check, gated on `PIPY_SKIP_VERSION_CHECK`/`PIPY_OFFLINE`
  and an `enableInstallTelemetry`/update-check setting whose pipy default is
  **false** (pipy is a local `uv`-driven project, not a published auto-updating
  binary). pipy must perform no network ping by default. This is the one place
  pipy intentionally diverges from Pi's default-on telemetry; everything else
  reaches Pi-equivalent capability.
- No secrets/credentials/identifiers in any check; only a version string when
  the user has explicitly opted in.

Shipped: `pipy --version` / `-v` prints the package version. `pipy update
self|pipy [--force] [--dry-run]` performs explicit install-method-aware
self-update planning and uses a stdlib PyPI version check unless
`PIPY_OFFLINE` or `PIPY_SKIP_VERSION_CHECK` is set. Automatic package-manager
updates require `PIPY_SELF_UPDATE_PACKAGE` so pipy never guesses an unrelated
published distribution name. The legacy
`pipy_harness.native.version_check` opt-in telemetry gate
(`update_check_enabled` / `resolve_telemetry_enabled`) remains default-off:
`PIPY_TELEMETRY` overrides the `enableInstallTelemetry` setting (pipy default
`false`), and `PIPY_OFFLINE` / `PIPY_SKIP_VERSION_CHECK` force it off.

## Settings Migration

Reproduce Pi's `migrateSettings` on every load (and re-apply on write so old
files are normalized):

Three distinct deletion behaviors apply — do not generalize one to another:

- Rename keys (`queueMode` → `steeringMode`, `websockets: boolean` →
  `transport` with `true`→`websocket`/`false`→`sse`): Pi applies the rename
  **only when the replacement key is absent**, and deletes the legacy key only
  in that case. If the new key already exists, the legacy key is **left
  untouched** (the new value wins on read and the legacy key may remain in the
  file). pipy mirrors this.
- `skills` object form `{ enableSkillCommands, customDirectories }`: this is
  **not** like the rename keys. Whenever `skills` is an object, Pi **always**
  replaces it — with the `customDirectories` array when that array is present
  and non-empty, otherwise deleting the `skills` key — regardless of any other
  field. Only the `enableSkillCommands` **hoist** is conditional: the value is
  copied to the top-level `enableSkillCommands` only when a top-level
  `enableSkillCommands` does not already exist. So an object `skills` never
  survives migration even if the top-level `enableSkillCommands` is already set.
  pipy mirrors this.
- `retry.maxDelayMs` → `retry.provider.maxRetryDelayMs`: this is also **not**
  like the rename keys. Whenever `retry` is an object, Pi **always deletes**
  `retry.maxDelayMs` — unconditionally, even if `retry.provider.maxRetryDelayMs`
  already exists. The replacement-absent check only governs whether the legacy
  value is **copied into** `retry.provider.maxRetryDelayMs`; the legacy key is
  removed regardless. So `retry.maxDelayMs` never survives migration. pipy
  mirrors this unconditional deletion.

pipy-specific migrations: import the existing local-state values into settings
the first time the settings system runs, without breaking the runtime-state
files:

- `NativeDefaultsStore` provider/model → `defaultProvider`/`defaultModel`
  (settings becomes the source of truth; the state file may remain as a cache).
- `NativeThemeStore`/`PIPY_THEME` → `theme`.
- `PromptHistoryStore` enabled flag → a `promptHistory.enabled` setting (or an
  agreed key), so the `/settings` toggle reads/writes settings.

Keybinding name migration is handled separately by the keybindings loader
(above). Migration must be idempotent and must never drop unknown keys.

## Related Pi Surfaces Required for Full Parity

These Pi surfaces are part of the settings/config story but live outside
`settings.json`. They are required for full parity and pipy must provide
equivalents (here or by cross-reference):

- Environment overrides:
  - `PI_CODING_AGENT_DIR` (Pi `config.ts`) overrides the global agent config
    directory (`getAgentDir()`). pipy already has the equivalent override chain
    for its global config home — `PIPY_CONFIG_HOME` → `${XDG_CONFIG_HOME}/pipy`
    → `~/.config/pipy` — which is the pipy analogue of `PI_CODING_AGENT_DIR`.
  - `PI_TELEMETRY` (Pi `core/telemetry.ts`) overrides install telemetry when set
    to `1`/`true`/`yes` or `0`/`false`/`no`, taking precedence over the
    `enableInstallTelemetry` setting. pipy's analogue is `PIPY_TELEMETRY` with
    the same accepted values; combined with `PIPY_OFFLINE`/
    `PIPY_SKIP_VERSION_CHECK` and the default-off `enableInstallTelemetry`
    setting (see Version/Update Checks).
- Auto system-prompt files: `.pi/SYSTEM.md` / `~/.pi/agent/SYSTEM.md` (replace)
  and `.pi/APPEND_SYSTEM.md` / `~/.pi/agent/APPEND_SYSTEM.md` (append), with
  pipy equivalents under `.pipy/` and `<config>/`. These are specified in
  System-Prompt Replace/Append Files above and are part of the parity surface,
  not just the CLI flags.
- Custom provider/model configuration is **not** part of `settings.json`. Pi
  keeps custom providers/models, overrides, and per-model request auth in a
  separate `models.json` (Pi `core/model-registry.ts`,
  `getModelsJsonPath() = join(getAgentDir(), "models.json")`). pipy's
  provider/model catalog and any custom-provider configuration are tracked
  separately — see [provider-catalog.md](provider-catalog.md) — and are out of
  scope for this settings/config/keybindings track.

## Invariants

These hold throughout the track, not as later deferrals:

- pipy-owned Python boundaries. Not a TypeScript port; not the `pi-tui`
  keybindings library. Mirror Pi's vocabulary and behavior, implement with
  dataclasses, stdlib JSON, and pipy's existing store patterns.
- Stdlib-only. No new runtime dependencies (no pydantic, jsonschema, attrs,
  `proper-lockfile`). JSON parse/serialize, manual dict validation, and a
  stdlib advisory lock only.
- Reuse existing local-state store patterns (`NativeDefaultsStore`,
  `PromptHistoryStore`) for owner-only dirs and env-overridable paths. Pi guards
  `settings.json` writes with a lockfile only; any atomic temp-write +
  `chmod 0600` + replace for `settings.json` is a pipy hardening choice, not Pi
  parity.
- Config home = `PIPY_CONFIG_HOME` → `${XDG_CONFIG_HOME}/pipy` →
  `~/.config/pipy` for global; `.pipy/settings.json` for project (read and
  write). pipy does not read `.claude/settings.json` for settings (Pi reads only
  `.pi/`). Reuse the exact global-config-home chain already used by
  `workspace_context` and `extension-api.md`.
- Deep-merge precedence: global < `.pipy` project < CLI/env. Top-level nested
  objects are shallow-merged one level (matching Pi `deepMergeSettings`); deeper
  nested objects (e.g. `retry.provider`), top-level scalars, and arrays replace
  wholesale.
- Field-scoped, lock-guarded writes that preserve unknown keys and only rewrite
  modified fields/nested keys (atomic temp-replace + `chmod 0600` is an optional
  pipy hardening choice, not Pi parity). A scope with a parse/load error is never
  written back over.
- Forward compatibility: unknown and not-yet-honored keys are accepted and
  round-tripped, never dropped, so Pi-written and future config survive.
- No "metadata-first privacy" restriction on settings/keybindings/scoped-models/
  transport/resource-enablement: these reach full Pi-equivalent capability and
  are ordinary local config.
- Secrets/tokens stay out: no API keys or OAuth credentials are written to any
  settings file or session archive; auth stays in the dedicated auth stores.
  System-prompt bodies and context-file bodies remain out of the archive
  (record only safe source/sha/length metadata), because they can carry project
  content.
- `/reload`, `/changelog`, `/hotkeys`, `/scoped-models`, and `pipy config` run
  no provider turn and no model-visible tool call, and degrade to safe
  diagnostics in the captured-stream / non-TTY fallback.
- Update/telemetry network access is opt-in and off by default; default runs
  perform no network ping.
- Each slice ships focused tests, a green `just check`, updated docs, a
  conventional commit, and stops for review.

## Implementation Milestones (reviewed slices)

The track may land in reviewed milestones; the objective is full
Pi-equivalent capability. Work is complete only when the conformance gate
passes.

1. Docs only (this file) plus backlog/pi-parity links. No runtime behavior.
2. Settings core: `pipy_harness.native.settings` with a `Settings` value object
   (typed getters/setters), the deep-merge + precedence resolver, the
   migration pass (Pi migrations + pipy local-state imports), field-scoped
   lock-guarded writes with a stdlib advisory lock (optional `chmod 0600`
   temp-replace as a pipy hardening choice), parse-error isolation, and
   unknown-key round-trip. Discovery for `<config>/settings.json` and
   `.pipy/settings.json` (no `.claude/settings.json`). Focused unit tests for
   precedence, migration, partial-write merge, parse-error fallback, and
   unknown-key preservation. No REPL wiring.
3. Wire settings into startup/runtime: `defaultProvider`/`defaultModel`,
   `theme`, `quietStartup`, `hideThinkingBlock`, editor padding, autocomplete
   max-visible, hardware cursor, clear-on-shrink, `httpIdleTimeoutMs`, and the
   `promptHistory.enabled` toggle now read from settings (state files become a
   cache/back-compat). `/settings` overlay reports the resolved values.
4. Keybindings: `pipy_harness.native.keybindings` with the default `KEYBINDINGS`
   table, `keybindings.json` load (single key spec or array of alternatives),
   in-memory legacy-name migration and canonical ordering (never written back),
   malformed-file fallback to defaults, and a context-scoped resolver.
   Bind the actions the product TUI already implements; keep the rest present
   with defaults. Add `/hotkeys` rendering from the resolved bindings.
5. System-prompt inputs: `--system-prompt` (replace, text-or-file) and
   repeatable `--append-system-prompt` (append, text-or-file), plus the
   `SYSTEM.md` / `APPEND_SYSTEM.md` auto-discovery files, composed into the
   prompt builder around `workspace_context`, with safe-metadata-only recording.
   Read behavior matches Pi: unbounded read, warn-and-fall-back-to-literal on an
   unreadable file (not fail-closed). Add `--no-context-files`/`-nc`.
6. Delivery/transport/compaction/retry/branch-summary settings: accept,
   round-trip, report, and honor where pipy has the surface; document inert
   keys. Wire `retry.*` into the provider HTTP retry policy and `compaction.*`
   into `/compact` and the auto-threshold.
7. Scoped models: persist `enabledModels`, add a `/scoped-models` selector and
   `app.model.cycleForward`/`cycleBackward` cycling over the scoped set.
8. Resource enablement: a non-interactive `pipy config`
   (`--json` + enable/disable flags) that edits the `skills`/`prompts`/`themes`/
   `extensions`/`packages` arrays at a chosen scope and drives what
   `resources.py` registers; `enableSkillCommands` gate. Interactive
   `pi config`-style TUI selector as a later sub-slice.
9. `/reload`: re-read settings + keybindings, re-run resource discovery, re-apply
   derived UI settings, with streaming/compaction guards and error isolation.
10. `/changelog` + version surface: ship `CHANGELOG.md`, render `/changelog`,
    implement startup new-entry display with `lastChangelogVersion` +
    `collapseChangelog`, add `--version`, and add the opt-in (default-off)
    update check.

## Verification Plan

Add one top-level deterministic conformance gate and make it the implementation
source of truth:

```sh
uv run python scripts/parity_checks/settings_config_conformance.py --json
```

The conformance script drives pipy with the deterministic fake provider in a
temporary workspace and temporary config home (`PIPY_CONFIG_HOME` pointed at a
tmp dir, `PIPY_OFFLINE=1`), and fails unless the full settings/config/keybindings
surface works. It must verify:

1. Global `<config>/settings.json` is discovered; a missing project file does
   not fail; effective settings = deep-merge with project precedence.
2. Precedence: global < `.pipy/settings.json` < CLI (no `.claude/settings.json`
   read); top-level nested objects shallow-merge one level (e.g. `compaction`,
   `retry`), while deeper objects (`retry.provider`), scalars, and lists replace
   wholesale.
3. A field-scoped write to one setting preserves other (incl. unknown) keys in
   the file and only rewrites the modified field/nested key.
4. A malformed settings file is isolated to its scope (fallback `{}` + safe
   diagnostic) and is never written back over.
5. Migrations apply with three distinct deletion behaviors. (a) Rename keys
   (`queueMode`→`steeringMode`, `websockets`→`transport`): apply only when the
   replacement key is absent, and a pre-existing replacement key leaves the
   legacy key untouched. (b) `retry.maxDelayMs`→`retry.provider.maxRetryDelayMs`:
   `retry.maxDelayMs` is deleted unconditionally whenever `retry` is an object —
   even if `retry.provider.maxRetryDelayMs` already exists — so the legacy key
   never survives. (c) `skills` object: always replaced with `customDirectories`
   (or deleted when no non-empty `customDirectories`) whenever `skills` is an
   object, regardless of other fields; only the `enableSkillCommands` hoist is
   conditional (skipped when a top-level `enableSkillCommands` already exists),
   so an object `skills` never survives even if `enableSkillCommands` is already
   set. Idempotent; no unknown-key loss.
6. pipy local-state import: existing `NativeDefaultsStore`/`NativeThemeStore`/
   `PromptHistoryStore` values surface through settings without breaking the
   state files.
7. `keybindings.json` loads a single key spec or an array of alternatives,
   applies in-memory legacy-name migration (not written back), falls back to
   defaults (not prior bindings) on malformed input, and `/hotkeys` renders the
   resolved (overridden) bindings, not hardcoded defaults.
8. The 35+ default app bindings are present with their documented defaults.
9. Scoped models: `enabledModels` persists and constrains the model cycle; the
   `/scoped-models` selector runs no provider turn.
10. Delivery/transport/compaction/retry/branch-summary keys are accepted,
    round-tripped, and reported by `/settings`; honored where a surface exists.
11. `--system-prompt` (text or file) replaces the base prompt and
    `--append-system-prompt` (text or file, repeatable) appends, the `SYSTEM.md`
    / `APPEND_SYSTEM.md` auto-discovery files apply, an unreadable file warns and
    falls back to the literal input (not fail-closed), and the result reaches
    `ProviderRequest.system_prompt`; only safe metadata is archived (no body).
12. `--no-context-files` disables AGENTS.md / CLAUDE.md discovery and records no
    `workspace_instruction_files` metadata for the run.
13. Resource enablement: disabling a skill/prompt/theme via `pipy config`
    persists a `-pattern` entry (not a path removal) into the right settings
    array and removes it from what `resources.py` registers; re-enabling writes a
    `+pattern` and restores it; `enableSkillCommands=false` hides the
    `/skill:<name>` menu entries. The conformance fixture explicitly enables workspace-default
    discovery because it models a trusted synthetic workspace; production
    discovery remains fail-closed until the product trust boundary opts in.
14. `/reload` re-reads settings + keybindings + resources + theme, re-applies
    derived UI settings, runs no provider turn, refuses while streaming, and
    isolates a load error to its scope.
15. `/changelog` renders the changelog; startup shows new entries on a version
    bump and nothing on first run / resumed sessions; `collapseChangelog`
    condenses; `lastChangelogVersion` persists.
16. `--version` prints `VERSION`; the update check is off by default and makes
    no network request under default/`PIPY_OFFLINE` conditions.
17. No secrets/tokens are written to any settings file or the session archive;
    system-prompt and context-file bodies do not reach the archive.

Focused tests should cover:

- deep-merge precedence and one-level-shallow-merge vs wholesale-replace
  semantics (including `retry.provider` replaced wholesale);
- each Pi migration plus the pipy local-state imports, idempotent and
  key-preserving;
- field-scoped partial write under concurrent on-disk changes (advisory lock +
  re-read-and-merge);
- parse-error isolation per scope and no-write-back-over-error;
- keybindings single/array-of-alternatives parsing, in-memory legacy migration
  and ordering (not written back), malformed-file fallback to defaults, and
  context-scoped resolution of reused key specs;
- `/hotkeys` table built from resolved bindings;
- `--system-prompt`/`--append-system-prompt` and `SYSTEM.md`/`APPEND_SYSTEM.md`
  (text + file + repeat + unbounded read + warn-and-fall-back-to-literal on an
  unreadable file) round-tripping into the provider request, with
  body-not-archived assertions;
- `--no-context-files` suppressing discovery and metadata;
- resource enable/disable round-trip through settings into `resources.py`;
- `/reload` re-application and guards via a real-PTY product-path test;
- `/changelog` startup new-entry logic across first-run / bump / resume and
  `collapseChangelog`;
- version surface and default-off update check (no network).

Before treating implementation as complete, run:

```sh
uv run python scripts/parity_checks/settings_config_conformance.py --json
uv run pytest tests/test_native_settings*.py
uv run pytest tests/test_native_keybindings*.py
uv run pytest tests/test_native_settings_repl*.py
uv run pytest tests/test_native_coding_session_terminal_pty.py -k "settings or reload or hotkeys"
just check
```

Optionally add a Pi comparison smoke (e.g.
`scripts/tmux_settings_config_compare.sh <out-dir>`) to compare user-visible
semantics against the local Pi reference: `/hotkeys` reflects an edited
`keybindings.json`, `/reload` picks up an edited `settings.json`, `/changelog`
renders, and project `settings.json` overrides global. Exact Pi JSON
file-format matching is not the hard gate; deterministic pipy conformance is.

Update `docs/harness-spec.md`, `docs/backlog.md` (Pi Gap Queue item 2 and the
"settings/distribution polish" gap), `docs/pi-parity.md`, `README.md`, and this
spec to match shipped behavior, and get an independent review pass for the
settings-store and keybindings slices.

## Default tool selection

pipy implements Pi's `defaultTools` name and exact `+name`/`-name`
modifiers. pipy retains its existing seven builtin defaults (`read`, `ls`,
`grep`, `find`, `write`, `edit`, `bash`); Pi's current default subset differs.
`{"defaultTools": ["+codemode"]}` opts into the optional builtin after the
availability gate. See [installation and status](codemode.md#installing).
For example, a global `{"defaultTools": ["read", "bash"]}` plus a trusted project
`{"defaultTools": ["+codemode", "-bash"]}` resolves to read and codemode.
`pipy --tools +codemode` modifies that resolved selection; `pipy --tools read,codemode`
overrides it with a plain allowlist. If selected codemode is unavailable, one
warning is emitted and the remaining tools continue; nothing installs automatically.
`{"defaultTools": ["+tool_search"]}` activates the optional
[`tool_search`](mcp.md#tool-search) builtin, which is registered inactive and
needs no runtime.

Settings layers apply base defaults, global settings, trusted project settings,
then run overrides. A list containing plain names replaces inherited entries. A list
containing only modifiers appends to inherited entries in order; resolution
starts from plain names when present, otherwise the seven builtin defaults.
An empty list inherits a lower-layer list. Without an inherited list, it selects
no builtins. Other arrays still replace wholesale, and other object settings
retain the existing one-level merge.
Unknown/malformed values survive round-trip; the typed getter ignores nonstring
list entries and treats a non-list value as an empty selection. As in Pi, a selected
name that no tool has is ignored: after extensions load, pipy names such names
in one notice and starts (also after `/reload`), so a global `defaultTools`
may name a tool that only some projects' extensions register. Recognized but
unavailable builtin codemode is omitted without such a notice.

This setting selects initial builtins; default extension visibility remains.
Caller-injected plain registries keep their ownership and are not replaced or
widened by product defaults. CLI `--tools +codemode,-read` applies exact modifiers
on the resolved setting/default selection. A plain CLI allowlist overrides the
setting and retains existing builtin/extension filtering. Mixing plain names and
modifiers, or using wildcard modifiers, is an error. `--no-tools` and
`--no-builtin-tools` empty the default selection, so the setting is not read
with them and `+name` entries start from nothing; `--exclude-tools` applies
last (see [tool options](usage.md#tool-options)).
Allowlist and exclusion entries may be patterns in which `*` matches any
characters, and an allowlist of plain names keeps MCP tools registered; see
[tool options](usage.md#tool-options).

At a successful reload generation boundary, only newly added default names are
activated. New extension tools with exposure `direct` or `model-only` remain
visible under the initial default selection; tools with another exposure are not
activated by being registered
(see [tool model](extension-api.md#tool-model));
an explicit active-tool API selection keeps its existing ownership. Removed defaults stay active; tools disabled with `set_active_tools`
stay disabled unless the setting newly adds them. Optional registered ports stay
in the session registry, and the first selected availability result is reused for
that lifetime. Slow probing and concurrent probe waits run outside the shared
session lock; the cached result and one-warning ownership are synchronized.
Unavailable startup/reload presents one bounded transcript notice in a terminal
UI, or one stderr line headlessly, outside the session and probe locks. Unfiltered publication carries the latest live active selection under
the shared session lock, so preparation cannot overwrite an extension's accepted
selection. Explicit existing CLI filters retain their reload policy. A running
codemode parent keeps the callable tools and the executor of the snapshot it
took when it started, so a reload or a selection change does not reach it; an
extension tool that replaces a built-in is callable from scripts by its exposure
like any other tool (see [codemode](codemode.md#writing-a-script)).
