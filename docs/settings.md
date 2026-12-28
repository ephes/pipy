# Settings

Pipy reads JSON settings from a global config file and an optional project file.
Project settings override global settings, and nested objects are deep-merged.

| Location | Scope |
| --- | --- |
| `$PIPY_CONFIG_HOME/settings.json` | Global when `PIPY_CONFIG_HOME` is set |
| `${XDG_CONFIG_HOME}/pipy/settings.json` | Global fallback |
| `~/.config/pipy/settings.json` | Global default |
| `.pipy/settings.json` | Project settings for the current directory |

`~/.pipy` is also honored as a legacy/convenience config root when it already
exists. Pipy intentionally uses `.pipy`, not Pi's `.pi`, for project config.

Project settings load only when the final runtime directory is trusted. Pipy
stores saved decisions in `<global-config-root>/trust.json`; the closest saved
directory or ancestor wins. A global-only setting controls the fallback:

```json
{
  "defaultProjectTrust": "ask"
}
```

Accepted values are `ask` (the default), `always`, and `never`; `/settings`
exposes them as `Ask`, `Trust`, and `Do not trust`. For a single run,
`--approve` / `-a` trusts project inputs and `--no-approve` / `-na` blocks them
without changing `trust.json`; if repeated, the last flag wins. An unresolved
interactive `ask` opens the five-choice trust selector. `/trust` shows the saved
exact/inherited decision and current run state, then saves a next-restart
decision without hot-loading resources. Headless print/JSON/RPC paths fail
closed silently so their protocols stay clean.

Trust only controls which project inputs pipy loads. It is not a sandbox, and a
trusted project can still influence tools and execute extension code with the
pipy process's permissions.

Use `/settings` for common interactive controls and `/reload` after editing
settings by hand. Provider secrets stay in auth stores or environment variables;
do not put API keys in `settings.json`.

## Common examples

Choose a default model and theme:

```json
{
  "defaultProvider": "openai",
  "defaultModel": "gpt-4.1",
  "theme": "dark"
}
```

Set project-specific session files and quieter startup chrome:

```json
{
  "sessionDir": ".pipy/sessions",
  "quietStartup": true
}
```

Constrain Ctrl+P model cycling:

```json
{
  "enabledModels": ["openai/gpt-*", "anthropic/claude-*"]
}
```

## Settings reference

Pipy accepts and preserves the Pi-shaped settings below, but support is bounded
by the native Python runtime. Some fields are active only when the selected
provider, terminal, package source, or TUI surface supports them; otherwise they
are harmless future-compatible configuration rather than guaranteed behavior.
The notes call out the most important limits.

### Model and thinking

| Setting | Type | Notes |
| --- | --- | --- |
| `defaultProvider` | string | Default provider id. `/model` and CLI flags can override it. |
| `defaultModel` | string | Default model id for the provider. |
| `defaultThinkingLevel` | string | `off`, `minimal`, `low`, `medium`, `high`, or `xhigh`; provider request mapping is still provider-dependent. |
| `hideThinkingBlock` | boolean | Hide thinking blocks where the renderer/provider supports it. |
| `enabledModels` | string array | Patterns used by `/scoped-models` and Ctrl+P cycling. |

### Tools

| Setting | Type | Notes |
| --- | --- | --- |
| `defaultTools` | string array | The tools active at startup; `+name` and `-name` entries change the inherited selection. `+codemode` and `+tool_search` activate the two optional built-in tools. See [default tool selection](settings-config.md#default-tool-selection). |
| `codemode.mode` | `"on"` / `"only"` | How the [`codemode`](codemode.md#what-the-model-is-told) tool presents tools while it is declared. Default `on`: declared tools get a line on calling them from scripts appended to their description, and `codemode` lists only tools that are not declared by being registered. `only`: `codemode` lists every tool scripts can call, and active built-in and extension tools are left out of requests, so the model reaches them through `codemode`. Another value is `on`. |
| `codemode.inlineBudget` | number | Estimated tokens (characters / 4) the `codemode` description may spend on tool declarations. Default `3000`. Tools that do not fit are left out and found with `search_tools()`. `0` lists only namespaces. A value that is not a nonnegative number is the default. In a durable session it is the budget of the `codemode` prompt section, default `0`: names only, and scripts read declarations with [`api()`](durable-tools.md#code-mode-api-pi-19). |

The two `codemode` settings are read when a session starts and on `/reload`.
A program that embeds a session can replace them for that session
([`CodemodeOptions`](sdk.md#codemode-tool-search-and-mcp)).

### UI and startup

| Setting | Type | Notes |
| --- | --- | --- |
| `theme` | string | Active chrome theme name. Can also be changed in `/settings`. |
| `quietStartup` | boolean or `"header"` | `true` hides startup chrome; `"header"` keeps version/key hints and hides details. `--verbose` restores full chrome for one run. |
| `collapseChangelog` | boolean | Show condensed changelog output. |
| `editorPaddingX` | number | Input editor horizontal padding, `0`-`3`. |
| `autocompleteMaxVisible` | number | Visible autocomplete rows, `3`-`20`. |
| `showHardwareCursor` | boolean | Show the terminal cursor while the TUI positions it. |
| `promptHistory.enabled` | boolean | Enable local persistent prompt history. Off by default. |
| `defaultProjectTrust` | `ask` / `always` / `never` | Global scope only; project values cannot choose their own trust. Default `ask`. |

### Sessions and compaction

| Setting | Type | Notes |
| --- | --- | --- |
| `sessionDir` | string | Native product session root. CLI `--session-dir` wins. |
| `compaction.enabled` | boolean | Enable automatic summaries. Known oversized requests still refuse when disabled. |
| `compaction.reserveTokens` | nonnegative integer | Estimated output allowance, default `16384`; not an adapter-enforced output cap. |
| `compaction.contextWindow` | positive integer | Optional pipy-only deployment ceiling for the selected model; the smaller of this and its declared window applies. |
| `compaction.keepRecentTokens` | number | About how many recent tokens a durable session keeps verbatim when it is summarized, default `20000`. A legacy JSONL session ignores it and keeps whole user groups. |
| `branchSummary.reserveTokens` | number | Token budget for abandoned-branch summaries. |
| `branchSummary.skipPrompt` | boolean | Skip the `/tree` branch-summary prompt. |

A durable session (the default) summarizes its older history before a request
that would reach the context window less `compaction.reserveTokens`. An invalid
`reserveTokens` or `contextWindow` takes its default there. See
[Compaction](compaction.md#automatic-compaction-in-durable-sessions). The rest
of this section describes legacy JSONL sessions.

Known context limits govern an estimated request budget, including system text,
messages, tools, images, framing, safety and the output reserve. Unknown model
limits retain the legacy count/byte compaction trigger unless an explicit ceiling
is configured. Catalog defaults and fallback copies are not declarations. These
estimates do not guarantee provider fit. A reserve at or above a known window,
or a configured boolean/null/string/fractional/invalid limit, refuses the request
with a bounded configuration notice; absent keys retain their defaults. `/settings`
still reports invalid configuration safely. Effective policy is captured once per
provider iteration; later settings changes apply to the next attempt.

See [Compaction](compaction.md) for the single summary attempt, durable first-turn
boundary and recovery options. This optional ceiling uses the same trusted
settings layers as other preferences and is not discovered provider capability.

### Retry, delivery, and transport

| Setting | Type | Notes |
| --- | --- | --- |
| `retry.enabled` | boolean | Enable agent/provider retry policy. RPC `set_auto_retry` accepts only an exact boolean, writes this effective setting through the trusted settings owner, and refuses a conflicting CLI or environment override. |
| `retry.maxRetries` | number | Global maximum retry count (default 3). Like Pi, every provider's transient failures are retried in ordinary turns and auxiliary summaries, also after partial output; see [Retries](providers.md#retries). |
| `retry.baseDelayMs` | number | Initial exponential retry delay in milliseconds (default 2000); turn retries wait `baseDelayMs * 2^(n-1)` without jitter. |
| `retry.provider.timeoutMs` | number | Provider idle-timeout override in milliseconds; inherits `httpIdleTimeoutMs`; `0` disables. |
| `retry.provider.maxRetries` | number | OpenAI-Codex retry-count override; invalid/unset values inherit `retry.maxRetries`. |
| `retry.provider.maxRetryDelayMs` | number | Cap for exponential, jitter, and server-requested retry delays. |
| `steeringMode` | string | `one-at-a-time` or `all`; active only for the shipped queue surfaces. |
| `followUpMode` | string | `one-at-a-time` or `all`; active only for the shipped queue surfaces. |
| `transport` | string | `auto`, `sse`, or `websocket` where a provider supports choices; OpenAI-Codex applies it with WebSocket-first fallback semantics. |
| `httpIdleTimeoutMs` | number | Header/body idle timeout in integer milliseconds; default `300000`; `0` disables. Applies to every provider's model requests: to socket idleness, not total turn time (OpenAI-Codex WebSocket receives included). A provider that does not stream sends its answer at once, so there it bounds the whole generation. |
| `websocketConnectTimeoutMs` | number | WebSocket open timeout in integer milliseconds; default `15000`; `0` disables. |

### Resources and packages

| Setting | Type | Notes |
| --- | --- | --- |
| `packages` | array | Installed local-path or managed-git package sources, or objects with resource filters. |
| `extensions` | string array | Extension path patterns. The built-in extensions are `builtin:codemode`, `builtin:tool-search` and `builtin:mcp`; `-builtin:mcp` turns the built-in MCP support off, `-builtin:codemode` and `-builtin:tool-search` remove those tools. As in Pi, `-builtin:<name>` and `+builtin:<name>` name one exactly, and a `!pattern` glob such as `!builtin:*`, `!**/builtin:mcp` (a `**/` also matches no directory), `!builtin:{mcp,codemode}` or `!builtin:+(mcp|codemode)` turns off every built-in extension it matches, read as Pi's minimatch reads it; the entries are also tried on the path relative to the settings file's directory, resolved against the workspace, as in Pi (`!../builtin:mcp` in a project's `.pipy/settings.json`); in one array `-` wins over `+`, which wins over `!`. A matching `!`, `+` or `-` entry in project settings decides over the user-level ones, the last such entry winning. See [turning MCP off](mcp.md#turning-mcp-off). |
| `skills` | string array | Skill path patterns. |
| `prompts` | string array | Prompt-template path patterns. |
| `themes` | string array | Theme path patterns. |
| `enableSkillCommands` | boolean | List skills as `/skill:<name>` commands in the slash menu. |

Resource arrays support include/exclude patterns as used by `pipy config`.
Local-path and managed-git package sources are supported; PyPI/npm package
sources remain deferred pending supply-chain policy.

### Privacy and network behavior

`enableInstallTelemetry` is accepted, but pipy's default is off. Use `--offline`
or `PIPY_OFFLINE=1` to disable startup network operations for a run. Auth
credentials and API keys are handled outside `settings.json`.

`deviceId` is this installation's stable ID (a UUID). Pipy creates it in the
global `settings.json` the first time a login needs it (Sign in with ChatGPT
sends it to OpenAI as the agent host ID) and reuses it afterwards. A
`deviceId` in project settings is ignored, so a committed project file cannot
give every clone the same ID.

## Project overrides

When the project is untrusted, this entire scope is skipped without opening or
parsing `.pipy/settings.json`; global settings and CLI overrides still apply.

Nested project objects merge over global objects:

Global `settings.json`:

```json
{
  "theme": "dark",
  "compaction": { "enabled": true, "reserveTokens": 16384 }
}
```

Project `.pipy/settings.json`:

```json
{
  "compaction": { "reserveTokens": 8192 }
}
```

The effective settings keep `theme: "dark"` and `compaction.enabled: true`, but
use `compaction.reserveTokens: 8192`.
