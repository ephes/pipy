# Pi-Style Provider And Model Catalog

For current transport delivery, cancellation and verification scope, use the
[provider capability and evidence matrix](provider-capabilities.md). Catalog
construction and request-shape coverage do not establish live streaming.

Status: catalog foundation (2026-06-02) plus product provider construction for
the OpenAI-Chat-Completions API family (2026-06-03), the Tier 1 api-key families
`anthropic-messages`, `openai-responses`, `mistral`, the Tier 2 composed-endpoint
families `google-generative-ai`, `azure-openai-responses`,
`cloudflare-workers-ai`, and the Tier 3 IAM families `amazon-bedrock`,
`google-vertex` (2026-06-03), gated end to end. Every real adapter family, plus
`openai-codex-responses` and the deterministic `fake` bootstrap, is now built by
the total construction boundary (`native/provider_construction.py`);
`openai-codex-responses` receives its settings-derived timeout, retry, and
transport configuration through the threaded `ConstructionOptions`.
A models.json custom provider/model now runs a real turn using the catalog
baseUrl/model/auth/headers/routing/thinking, in both the REPL and the one-shot
`pipy run` path. Startup `--native-provider`/`--native-model` resolution now
also routes through the catalog. Extension-registered providers now contribute
temporary per-run catalog rows and construct through their registered
`ProviderPort` factories. The provider/model catalog construction track is
fully wired for current provider sources (only documented adapter follow-ons
remain — see below).

## Bounded catalog refresh (RF-P3)

Status: complete, 2026-10-18. The five metadata corrections passed 474 focused
checks, independent high-effort review and full `just check` (12,790 passed, two
skipped). Catalog conformance and pinned Pi session-tree/automation comparisons
also passed. These align existing rows with the pinned Pi catalog; they do not
establish live provider prices, service limits or access.

Reference checkout: `c268154ca1171c2f9eefe75d3d7372a68aada2d5`. Its generated
`packages/ai/src/providers/data/.manifest.json` is dated
`2026-10-17T19:08:42.111Z`, SHA256
`49de22696fb71f3f128476debb581de01c314dcdc187338dda0a82e8f8e8af91`.
The hydrated JSON files are generated/untracked inputs, so provenance below uses
filename, API group, model key and field rather than nonexistent source blob
links. Every model key below has the `chat:` prefix in its API group.

| Existing provider/model | Corrected field | Pinned value | Generated source file / API group |
| --- | --- | --- | --- |
| `anthropic/claude-sonnet-5-5` | `cost.cacheRead` | 0.1 per million tokens (was 0.2) | `anthropic.json` / `anthropic-messages` |
| `github-copilot/claude-sonnet-5.5` | `cost.cacheRead` | 0.1 per million tokens (was 0.2) | `github-copilot.json` / `anthropic-messages` |
| `anthropic/claude-sonnet-4-5` | `contextWindow` | 200,000 (was 1,000,000) | `anthropic.json` / `anthropic-messages` |
| `anthropic/claude-sonnet-4-5-20250929` | `contextWindow` | 200,000 (was 1,000,000) | `anthropic.json` / `anthropic-messages` |
| `mistral/mistral-small-latest` | `contextWindow` | 262,144 (was 256,000) | `mistral.json` / `mistral-conversations` |

Sonnet 4.5's 64,000 maximum output and Mistral Small's 256,000 maximum output
remain unchanged, as do row count, effort maps, compatibility flags and routes.
Context metadata reaches the selected model's admission/compaction budget and
footer denominator; `models.json` overrides remain authoritative and an explicit
settings context ceiling still constrains admission. Output reserve comes from
settings, not the catalog's maximum-output field. Cache pricing reaches usage
accounting; subscription authentication adds the footer marker without waiving
that accounting.

The same fresh-input drift command reports 12 findings across 97 shared rows,
with `stale: []`, after removing exactly the five selected differences. Exit 1
is intentional while these twelve findings remain visible. No rows, effort
flags or allowlist entries were added, and freshness checks remain enforced.

| Deferred finding | Source/runtime impact and required behavior gate |
| --- | --- |
| `anthropic/claude-opus-5`: thinking map | Pi permits disabled thinking with managed per-message effort for this model. Gate the disabled/managed-effort request and replay behavior before changing the off map. |
| `openai/gpt-6.1-sol`: mid-conversation effort flag | Gate `configuration_update` items, recorded `providerThinkingLevel`, stable top-level effort (`medium` in Pi) and ChatGPT sign-in exclusion. |
| `openai/gpt-6-sol`: mid-conversation effort flag | Same Responses protocol gate, with explicit coverage of this selection. |
| `openai/gpt-6-luna`: mid-conversation effort flag | Same gate using the `openai-responses` chat row, not the separate same-id decisions API row. |
| `openai/gpt-6-astra`: mid-conversation effort flag | Same gate with durable effort/replay coverage for this selection. |
| `amazon-bedrock/us.anthropic.claude-haiku-5-5`: missing row | Pi's Converse metadata requires adaptive thinking and tier pricing; pipy's InvokeModel path also needs exact body/cache/auth evidence for this profile. |
| `amazon-bedrock/us.anthropic.claude-sonnet-5-5`: missing row | Gate the exact InvokeModel body, signing, output/thinking/cache behavior; a matching adaptive model marker is not endpoint evidence. |
| `anthropic/claude-haiku-5-5`: missing row | Gate disabled/adaptive managed-effort semantics, durable replay and the greater-than-100K pricing tier. |
| `github-copilot/claude-haiku-5.5`: missing row | Gate Copilot-specific auth/headers and compatibility flags, disabled/adaptive behavior and tier pricing; do not copy direct Anthropic flags. |
| `github-copilot/gemini-4-argon`: missing row | Gate its Chat API request with no developer role, reasoning effort or store field, plus Copilot auth and replay. |
| `google/gemini-4-argon`: missing row | Gate Gemini 4's discrete `thinkingLevel` rather than token `thinkingBudget`, API-key routing and its 32,768 maximum output. |
| `google-vertex/gemini-4-argon`: missing row | Gate the same level recognizer through Vertex ADC/project/location routing and its distinct 65,536 maximum output. |

The deferred rows/fields come from the same manifest and their provider JSON
files/API groups. They are individual future behavior decisions, not claims
that the adapter or credentials already support every new selection.

The 2026-09-29 model-currency refresh against Pi `4df157433` makes the
built-in rows, defaults and thinking maps current. Every value comes from Pi's
generator (`packages/ai/scripts/generate-models.ts` run against models.dev).

- **New rows.**
  - anthropic: Claude Opus/Sonnet 5.5, Opus/Sonnet 5, Fable 5/5.1, Opus 4.8
    and Haiku 4.5.
  - openai and openai-codex: GPT-6 Sol/Luna/Astra and GPT-5.6 Terra/Luna. The
    OpenAI Responses provider also gets GPT-5.6 Sol.
  - google and google-vertex: Gemini 3.5 Flash and 3.1 Flash Lite.
  - amazon-bedrock: Bedrock `us.` mirrors of the Claude 5.x, Fable 5, Opus 4.8
    and Haiku 4.5 rows.
- **Corrected rows.** Existing rows Pi still ships (openai and Codex GPT-5.5,
  GPT-5.4, Opus 4.7, Sonnet 4.5, Gemini 3.1 Pro, and others) now carry Pi's
  cost, context window and thinking map. Codex GPT-5.6 Sol is back to Pi's 272K
  context (Pi `35f12c8c7`), and the footer meter follows. The retired Codex
  GPT-5.4 row is gone (Pi `2e6fe2f98`).
- **Defaults.** Every provider default now mirrors Pi's
  `defaultModelPerProvider`:

  | Provider | Default |
  |---|---|
  | anthropic | `claude-opus-4-8` |
  | google and google-vertex | `gemini-3.1-pro-preview` |
  | amazon-bedrock | `us.anthropic.claude-opus-4-6-v1` |
  | azure-openai | `gpt-5.4` |
  | openrouter | `moonshotai/kimi-k2.6` |
  | cloudflare | `@cf/moonshotai/kimi-k2.6` |
  | mistral | `devstral-medium-latest` |
  | openai-completions | `gpt-5.5` |

  `openai-completions` is a pipy-only provider name, so it takes Pi's `openai`
  default.
- **Thinking maps follow Pi's `null` semantics.** A level mapped to `null` is
  not offered, and that now includes `off`. Claude Fable 5, Opus 5 and Opus or
  Sonnet 5.5, GPT-6 Astra, Azure GPT-5.4 and Gemini 3.x cannot switch thinking
  off. Shift+Tab skips unavailable levels, as in Pi.
- **OpenAI Responses, Azure and Codex.** An on-state level is clamped and then
  mapped, as Pi does at request time. An explicit `off` sends Pi's off-state
  `reasoning: {effort: map.off ?? "none"}` without a summary. It sends no
  `reasoning` field when the row maps `off` to `null`.
- **Google and Vertex** clamp a level before mapping it.
- **Anthropic adaptive thinking** follows Pi's runtime gate: explicit
  `compat.forceAdaptiveThinking: true`. Built-in adaptive rows carry that flag,
  so a `models.json` row needs it to use the adaptive path. `max` reaches
  `output_config.effort`. The explicit `thinking:{type:"disabled"}` is skipped
  for rows that map `off` to `null`.
- **Bedrock** uses Pi's runtime adaptive list: Opus 4.6+, Opus 5, Sonnet 4.6
  and 5, and Fable 5.
- **Startup thinking level.** The initial level is `--thinking` ?? settings
  `defaultThinkingLevel` ?? `medium`, as in Pi. It is clamped to the startup
  model, so a fresh session on the anthropic default gets medium adaptive
  thinking. A model switch clamps the carried level to the new model, as Pi
  `setModel` does through `setThinkingLevel`. An explicit `:level` suffix keeps
  pipy's pass-through.
- **Footer context meter.** The meter reads the built-in row's context window
  and formats it like Pi's footer (`272k`, `1.0M`).

The MC6 refresh against Pi `1b347794e` adds GPT-6.1 Sol (Pi `12c416e1a`):

- **Rows.** `openai/gpt-6.1-sol`, `openai-codex/gpt-6.1-sol` and
  `github-copilot/gpt-6.1-sol` carry Pi's generated values: cost 2/10/0.1/2.5,
  272K context on OpenAI, 500K on Codex (updated 2026-10-17 against Pi
  `5712b134e`), 1.05M on Copilot, 128K output, image input and each
  provider's compat flags (tool search and explicit prompt-cache mode on
  OpenAI; tool search on Codex; Copilot's grammar-tools, mid-conversation
  system message and additional-tools flags). Pi's long-context price tier
  above 272K input is not carried, like every built-in tier.
- **Thinking.** The model rejects `reasoning.effort: "none"`, so every row maps
  `off` to `null`, like GPT-6 Astra: `off` is not offered, no off-state
  `reasoning` field is sent, and a carried `off` clamps to the lowest offered
  level. OpenAI and Copilot map `minimal` to `null`, so `off` clamps to `low`;
  Codex maps `minimal` to `low`, so `off` clamps to `minimal` and sends `low`.
  All three map `xhigh` and `max`.
- **Default.** Pi's `defaultModelPerProvider` now makes `gpt-6.1-sol` the
  `openai-codex` default; pipy's `default_model_per_provider` and the registry
  follow. The other defaults did not change in Pi's `4df157433..1b347794e`
  range.
- Pi also adds the model to `azure-openai-responses`. pipy's `azure-openai`
  carries only GPT-5.4 and GPT-4o/4o mini there, so it is not added.

Known deviations, owned by later slices:

- **OpenRouter Claude rows.** Pi routes them through `anthropic-messages` over
  OpenRouter; pipy has no such transport.
- **No clamp on an explicit `provider/model:level` suffix** (the plain REPL's
  `/model`, `--model`). Pi clamps it, while pipy passes it through. The TUI's
  `/model` takes no suffix: like Pi it matches exact references only.
- **The Responses on-state keeps pipy's `{effort}` shape.** Pi adds
  `summary`/`include`.
- **Prompt caching metadata, built-in pricing tiers and refusal fallback
  models are not carried.** `NativeModelCost.tiers` and `models.json`
  `cost.tiers` exist and price sessions (COST1), but the built-in rows have no
  tier data until the catalog sync (MC5) brings Pi's.

### Mid-conversation system messages

SYS1b ports Pi `9e05370b2`'s provider side of transcript system messages
([plan](specs/2026-09-30-sys1b-provider-system-messages-plan.md)). A request
carries the session's system messages next to its history
(`ProviderRequest.system_messages`, each anchored before the message it
precedes), but only when the bound adapter accepts them; the helpers in
`native/providers/transcript.py` port Pi's `resolveTranscript`,
`collapseSystemMessages`, `resolveTranscriptTools` and
`renderSystemMessageUpdate`. The first system message is the leading prompt
(plus pipy's out-of-band compaction summary); a later one renders as
`Updated system prompt section "NAME":` or `Removed system prompt section
"NAME".` text.

The leading prompt (SYS1c, [plan](specs/2026-09-30-sys1c-system-message-remainder-plan.md))
is shaped as in Pi on every path, collapsed or not: OpenAI Responses and Azure
send it as the first `input` item in the instruction role and send no
`instructions` (a request without messages sends its prompt as a user item,
never a bare string); Codex keeps `instructions` and sends Pi's
`"You are a helpful assistant."` when the prompt is empty; Chat Completions
uses the instruction role (`developer` for a reasoning model with
`supportsDeveloperRole`); Mistral uses `system`. An empty leading prompt sends
no message.

| API | Flags (explicit row value, default false) | Later system message |
| --- | --- | --- |
| openai-responses, azure-openai-responses, openai-codex-responses | `supportsMidConvoSystemMessages`, `supportsAdditionalTools`, `supportsToolSearch`, `supportsDeveloperRole` (default true) | tools it adds first (`additional_tools`, else a client `tool_search` pair seeded `system:<index>:<names>`), then a `developer` message (`system` for a non-reasoning model or `supportsDeveloperRole: false`) |
| openai-completions, cloudflare-workers-ai | `supportsMidConvoSystemMessages`, `supportsMidConvoToolAdditions`, `supportsDeveloperRole` (Pi `detectCompat`) | `{role: "system", tools}` for added tools, then the update in the instruction role |
| mistral | `supportsMidConvoSystemMessages` | a `system` message |
| anthropic-messages | `supportsMidConvoSystemMessages`, `supportsMidConvoToolChanges` | a `system`-role message held until the next assistant turn: the update text, then `tool_removal`/`tool_addition` blocks when native tool changes apply |
| google-*, bedrock | none | collapsed, as in Pi |

Tools: when later additions can be anchored (no removal or redeclaration in
the transcript), the top-level `tools` keep the leading message's tools and
later ones load in place; otherwise they are the request's current tools.
Anthropic's native tool changes need an initial tool and no redefinition;
then the initial tools stay immediate (cache marker on the last), Pi's
`__pi_deferred_placeholder__` follows, every later declaration is sent with
`defer_loading`, and the request adds the
`mid-conversation-tool-changes-2026-07-01` beta unless an `anthropic-beta`
header is configured.

The request collapses (today's request) when the model lacks the flag, or
when a `before_agent_start` suffix or a `before_provider_request` prompt
change forces the prompt. A session whose first system message is not its
leading message (made before SYS1a) has no leading prompt on a model with the
flag: every system message is a later one, as in Pi (Codex then sends the
default instructions, Anthropic no `system`, and additions load in place).
Tools a request hook withheld are hidden from every system message.

Anthropic mid-conversation effort (Pi `4e69b0c28`): on rows with
`supportsMidConvoEffort` (`claude-opus-5`, `claude-opus-5-5`,
`claude-sonnet-5-5`, `claude-fable-5-1`) the request always thinks adaptively
with `block_binding: {prefix_mismatch_behavior: "drop_block"}` and a
top-level `output_config.effort` of `high`; the active effort (the mapped
thinking level, `high` when unset) is an `{role: "system", content: [],
output_config: {effort}}` message at the end, and each earlier assistant
answer from the same provider that recorded its effort
(`providerThinkingLevel`, persisted on the message) is preceded by one with
that effort. The `mid-conversation-output-config-2026-07-01` and
`thinking-binding-controls-2026-08-01` betas lead the `anthropic-beta` list.

Known divergences, recorded as SYS1c in the backlog: tool `strict` fields and
Anthropic's other betas are not sent; a streamed partial or a stopped
assistant message carries no `providerThinkingLevel`; Pi's Codex adapter on a
model without `supportsMidConvoSystemMessages` sends only the initial system
message as `instructions` (dropping later section updates), where pipy sends
the replayed prompt.

### Catalog drift check

`catalog_data.py` stays hand-curated. `just catalog-drift` compares it with
Pi's generated catalog and reports where they differ. It is a manual check and
is not part of `just check` or CI.

The table stays curated because pipy carries about 70 of Pi's roughly 870 rows
for the providers it implements, and its rows follow pipy conventions a
generator would have to re-apply: provider renames, pipy adapter families
(Bedrock InvokeModel, Mistral Chat Completions, the Cloudflare adapter),
base-URL conventions, provider-prefixed display names and spelled-out partial
thinking maps. The plan is `docs/specs/2026-09-29-mc5-catalog-sync-plan.md`.

Pi's catalog JSON is gitignored build output, so generate it first:

```bash
# in ~/src/pi-mono (writes packages/ai/src/providers/data, the default input)
npm run hydrate:model-data
# or, in ~/src/pi-mono/packages/ai
node scripts/generate-models.ts --strict --json-only --json-output <dir>
```

Then run `just catalog-drift` from the pipy checkout, adding
`--pi-data <dir or models.json> --snapshot` for a `--json-output` directory. `PI_MONO`
overrides the default `~/src/pi-mono`. `--verbose` also lists every allowlisted
deviation, and `--json` prints the report as JSON.

- **Input age.** Normal runs require the manifest's timezone-aware `generatedAt`
  timestamp to be at most seven days old, matching the weekly maintenance
  cadence; timestamps more than five minutes in the future also fail. Old,
  invalid or missing timestamps exit 2 before a CLEAN verdict. Regenerate
  after updating Pi: age alone does not prove the data matches the checkout.
  For an intentional historical comparison, `--snapshot` disables the age
  check and labels the text/JSON report accordingly. A bare `models.json` has
  no manifest timestamp and therefore requires `--snapshot`; so does Pi's
  reproducible hydration of a published catalog with an epoch timestamp.
- **Provider names.** Pipy's `azure-openai` rows compare with Pi's current
  `azure` provider; their API remains `azure-openai-responses`.
- **Compared fields.** For every row both catalogs carry, the check compares
  `api`, `reasoning`, `input`, `cost`, `contextWindow`, `maxTokens`,
  `thinkingLevelMap`, `baseUrl`, the row's static `headers` (Copilot's editor
  headers), and every compat key pipy's request construction reads. Display
  names and cost tiers are not compared.
- **Thinking maps.** Maps are compared by what each side offers and sends per
  level. Pi treats an unmapped ordinary level as identity. pipy reads map keys,
  so a partial pipy map that forgets an identity level shows up as drift.
- **Rows on one side only.** A pipy row Pi does not ship is `pipy-only`; a Pi
  row pipy does not carry is `not-carried`.
- **Allowlist.** `scripts/catalog_drift_allowlist.json` lists intentional
  differences. Each entry has a `kind`, a `match` pattern over
  `provider/model-id`, an optional `except` list, a `field` and a `reason`.
  `deviation` marks an intentional difference. `pending` marks known drift that
  is waiting for a refresh; the report lists it in its own section.
- **Result.** Anything not allowlisted is drift. An allowlist entry that no
  longer matches anything is stale. Either one makes the check exit 1. Each
  drift line shows Pi's value in `_m(...)` keyword form, ready to paste into
  `catalog_data.py`. A missing or unreadable input exits 2.

The first run against Pi `4df157433` found rows MC1 had not refreshed. They
now carry Pi's values:

- the three Mistral rows: cost, context window and max tokens.
  `mistral-small-latest` is also now a reasoning row with Pi's map (`high`,
  and off sends `"none"`);
- Gemini 2.5 Pro on Google and Vertex: cost and context window;
- OpenRouter `openai/gpt-5.1-codex`: cost and Pi's map (low, medium or high,
  and thinking cannot be switched off);
- `openai-completions/gpt-4.1`: context window.

Pi marks Mistral Large and Small as image-capable. They stay text-only in
pipy, because its Chat Completions wire has no image serialization.

MC6 ran the check against Pi `1b347794e` (hydrated data generated
2026-09-29): clean, 97 shared rows. Against data older than Pi `12c416e1a`
(such as a `4df157433` checkout) the three `gpt-6.1-sol` rows report as
`pipy-only` until that checkout is refreshed; they are not allowlisted,
because an entry for them would be stale against current data.

The 2026-07-14 refresh against Pi `0.80.6` shipped GPT-5.6 Sol
(`openai-codex/gpt-5.6-sol`, image input) plus model-aware `max`
thinking: the vocabulary is now `off|minimal|low|medium|high|xhigh|max`, the
Codex request clamps an unsupported stored level to the nearest supported one and
emits it as `reasoning.effort` (Pi's per-request `clampThinkingLevel`), and
Shift+Tab cycles the extended levels only for models that map them. Later July
candidates must be audited and split by ownership: forced tool choice, OpenRouter
session affinity,
Copilot MAI routing, Bedrock/Cloudflare auth refinements, input-pricing tiers,
and generated catalog refreshes are not one request path and must not be bundled.

## Implemented (foundation + product construction)

The catalog is implemented through pipy-owned Python modules and gated by
`scripts/parity_checks/provider_catalog_conformance.py`, which now covers all of
Verification-Plan items 1-25 — including product provider-construction paths
for Chat Completions, non-completions families, `pipy run`, and startup
resolution plus extension-provider catalog wiring — at the construction/request
layer with capturing fake HTTP clients, all passing with no network. Product
turns for the
`openai-completions` API family (custom models.json providers, ds4, OpenRouter,
openai-completions) construct from the catalog via `native/provider_construction.py`
(`resolve_construction` + `build_provider`), invoked through
`NativeReplProviderState.provider_for`/`current_provider`:

- **Built-in catalog** (`native/catalog.py`, `native/catalog_data.py`):
  `NativeModelSpec`/`NativeModelCost` rows with real capability metadata,
  multiple rows per implemented provider, `default_model_per_provider`. ds4 is
  intentionally absent.
- **Matcher** (`native/model_resolver.py`): `find_exact_model_reference`,
  `parse_model_pattern` (`provider/id:level`, colon-in-id, strict vs scope),
  fuzzy alias-over-dated, `resolve_model_scope` (minimatch-style globs where
  `*`/`?` do not cross `/`), `resolve_cli_model` (provider inference + fallback
  synthesis).
- **`models.json`** (`native/models_json.py`): comment/trailing-comma strip,
  pipy-owned validation with dot-path errors, provider/per-model override
  deep-merge, custom-model merge by `provider+id`, graceful degradation,
  `refresh()`, dynamic `register_provider`/`unregister_provider`, OAuth
  modify-models hooks.
- **Routing** (`native/routing.py`): OpenRouter `provider` param + Vercel
  `providerOptions.gateway` (gated on `only`/`order`) reach the request body for
  the completions family via `extra_body`.
- **Thinking** (`native/thinking.py`): seven-level validation + per-model mapping
  (`off|minimal|low|medium|high|xhigh|max`), with Pi's
  `getSupportedThinkingLevels`/`clampThinkingLevel` (`available_thinking_levels`/
  `clamp_thinking_level`, where a `null` map entry, including `off`, removes the
  level) and a Responses-family clamp-then-map plus off-state
  (`resolve_responses_reasoning`) shared by OpenAI, Azure and Codex;
  the mapped value reaches the request as `reasoning_effort` (OpenAI-style) or
  nested `reasoning.effort` (OpenRouter) for the completions family.
- **Auth** (`native/auth_store.py`): owner-only auth store, `resolve_config_value`
  (literal/env-name/`!command`), env + ambient credential detection (Bedrock,
  Vertex ADC, Azure, Cloudflare), Pi-order request-auth resolution, `AuthStatus`
  labels (no `!command`/refresh on status), availability gate. For the
  completions family the resolved api key + merged headers reach the real call
  (`--api-key` wins), and a catalog-wired auth failure fails closed.
- **OAuth** (`native/oauth_providers.py`): stdlib registry for Anthropic
  (5-min expiry margin), GitHub Copilot (device-code login, token exchange,
  model list + policy enable, per-request `proxy-ep` base URL,
  `availableModelIds` filtering), and OpenAI Codex (no margin), with injectable
  HTTP. `OAuthCredentialCache` refreshes the Copilot token per request (see
  xai and GitHub Copilot below).
- **xai and GitHub Copilot** (backlog PR1/PR2, Pi `4df157433`; plan
  `docs/specs/2026-09-29-pr1-pr2-xai-copilot-plan.md`): Pi's 4 xai rows
  (`openai-responses`, `https://api.x.ai/v1`, `XAI_API_KEY`, default
  `grok-4.7`) and 34 github-copilot rows (10 `anthropic-messages`, 6
  `openai-completions`, 18 `openai-responses` with MC6's GPT-6.1 Sol, Copilot
  editor headers, default
  `gpt-5.4`), all with Pi's generated values. Request shapes:
  - the Responses adapter ports Pi `buildParams`: an on-state effort sends
    `reasoning.summary: "auto"` and `include: ["reasoning.encrypted_content"]`
    for every `openai-responses` row; xai sends the `include` on every
    reasoning request, off-state included; Copilot sends no off-state
    `reasoning`, even when `map.off` is a string;
  - all three adapters add Pi's Copilot headers after the row headers:
    `X-Initiator` (`agent` when the last message is not a user message),
    `Openai-Intent: conversation-edits`, and `Copilot-Vision-Request: true` when
    the request holds an image: an attachment the adapter sends (the Chat
    Completions adapter sends none) or an image in a tool result;
  - the Anthropic adapter authenticates Copilot with `Authorization: Bearer`,
    never `x-api-key`, and sends no session-affinity header;
  - the Chat Completions default ("openai" format) branch sends
    `reasoning_effort` only when `compat.supportsReasoningEffort` resolves
    true, as in Pi, so Copilot's Gemini/Kimi rows send none.
  Auth: `/login github-copilot` runs the device flow and stores the credential
  (`refresh` = GitHub token, `access` = Copilot token, `expires`,
  `enterpriseUrl`, `availableModelIds`); `COPILOT_GITHUB_TOKEN` is sent as-is
  to the default endpoint. `ModelRuntime.construct` (owner thread) snapshots
  the stored credential and binds a `PerRequestOAuthProvider`. Each
  `complete()` asks the lock-protected `OAuthCredentialCache` for a credential
  valid for five more minutes and rebuilds the adapter with that token and its
  base URL, regenerating an `authHeader` `Authorization` header. A refresh that
  gets no answer, a 429 or a server error fails the request as `retryable`; a
  refused login does not. Preparing or reconstructing a durable checkpoint
  refreshes nothing. `complete()` never reads
  the `AuthStore`. `get_available()`, the `/model` options and direct
  `/model <ref>` selection filter Copilot rows by the newest known
  `availableModelIds` (reason `not-in-account`). Deviations: the refreshed token is kept in memory, not
  persisted (Pi persists under a file lock); the 429 retry does not read
  `Retry-After`; Pi's xAI OAuth login and cost tiers are not ported; Copilot
  no longer uses a load-time `modify_models` base-URL rewrite (Pi removed it).
- **OpenAI Sign in with ChatGPT** (`native/oauth_providers.py`
  `OpenAIChatGPTOAuthProvider`, Pi `02eed88fd`): the `openai` provider is a
  built-in OAuth provider next to `OPENAI_API_KEY`. `/login openai` runs Pi's
  public-client PKCE flow (dynamic client registration, the issued `client_id`
  from the callback, the `deviceId` setting as `ext_agent_host_id`, a
  `127.0.0.1:1455` callback listener raced by a pasted redirect URL) and stores
  `{type, access, refresh, expires (-3 min), clientId, scopes}` under `openai`.
  A stored OAuth `openai` credential binds a `PerRequestOAuthProvider` like
  Copilot, keeping the row's base URL (Pi `toAuth` returns only the key).
  OpenAI rotates the refresh token, so `openai` is in
  `PERSISTED_OAUTH_REFRESH_PROVIDERS`: `OAuthCredentialCache` refreshes it
  through `auth_store.modify_stored_credential` under the `auth.json.lock`
  file lock (Pi `resolveStoredOAuth`: re-check expiry under the lock, reuse a
  credential another process refreshed, persist the rotated one), and
  `AuthStore.set`/`remove` merge one key into the file under the same lock
  (Pi `AuthStorage.modify`/`delete`), so an owner-thread write cannot revert a
  rotated token. Reading treats an unreadable `auth.json` as no logins; every
  write refuses it (`AuthFileUnreadableError`) and leaves the file unchanged.
  The Responses adapter omits `prompt_cache_retention` and
  `prompt_cache_options` for Pi's `isChatGPTSignIn` (provider `openai`, base
  URL exactly `https://api.openai.com/v1`, key not starting `sk-`); a
  `subscription_sharing_usage_limit_exceeded` error names the code and the
  provider's message and links to ChatGPT usage (after a space: pipy error
  messages are one line); the retry classifier never retries that code and
  retries `subscription_sharing_usage_unavailable`/`_user_unavailable`.
  `is_using_subscription("openai")` follows the stored credential type.
  Deviations: `agent_name_hint` is `pipy`; the line-based `/login` waits for
  the callback on an empty line instead of racing it; pipy's `/login` still
  has no auth-type selector or API-key dialog; Pi's provider display name
  "OpenAI Codex (legacy)" has no pipy surface.
- **ds4 reframe** (`native/ds4.py` + `docs/examples/ds4.models.json`): ds4 is a
  `models.json` custom provider; the `PIPY_DS4_BASE_URL`/`PIPY_DS4_API_KEY`
  env shim synthesizes the same entry.
- **CLI/REPL** (`native/catalog_state.py`, `cli.py`, `native/repl_state.py`):
  `--list-models [search]` (Pi column parity, verified live against
  `pi --list-models`), the TUI `/model` selector over the available models
  (`get_available()`, Pi `getAvailableSnapshot`) and `/model <ref>` by Pi's
  exact reference match (DF1-F7b), the settings dialog's list /
  `model_options()` over the full catalog with the shared availability gate
  (the tool-capability probe builds via `provider_for`, so a custom provider
  is probed as it will be used), and the plain REPL's direct `/model <ref>`
  resolved through the shared `resolve_cli_model`
  (exact/bare/fuzzy/`:level`/colon-in-id/invalid-suffix fallback) gated by
  availability. Extension `ctx.set_model(...)` uses the same resolver and
  construction boundary through a detached three-phase adapter: fallible
  catalog/provider preparation outside the session mutex, exact
  generation/gate/terminal/selection/binding checks plus assignment-only coding
  rebind under it, and footer/default persistence after unlock. Stale or
  superseded prepared providers cannot replace the newer live selection, and
  construction/default-write failures expose only bounded type-level
  diagnostics rather than credential or provider-private detail.
- **Extension providers** (`native/extension_provider_catalog.py`,
  `native/catalog_state.py`, `native/repl_state.py`): activated Python
  extensions that call `api.register_provider(ExtensionProvider(...))`
  contribute safe transient provider/model rows to the active catalog. Rows
  appear in `--list-models`, `/model`, startup selection, and scoped model
  matching for that run; selecting one constructs the registered `ProviderPort`
  with the selected model in `ProviderContext.model_id`. `/reload` recomputes
  contributions from current extension discovery and settings filters, and
  `unregister_provider(name)` hides extension rows while restoring any built-in
  provider rows it overrode. Absolute extension paths, factories, provider
  payloads, prompts, and source bodies are not catalog/listing metadata.

Tier 1 catalog construction (shipped 2026-06-03):

- `anthropic-messages`, `openai-responses`, and `mistral` are catalog-constructed
  by `build_provider`. Each derives its endpoint by appending the family path
  suffix to the catalog `base_url` (`/v1/messages`, `/responses`,
  `/chat/completions`), routes the resolved key into the family's native auth
  header (anthropic `x-api-key`; the others `Authorization: Bearer`, with an
  explicit models.json `Authorization` winning), merges models.json/model
  headers, and places the mapped thinking effort in the family's native body key
  (responses `reasoning.effort`; anthropic adaptive `output_config.effort` for
  the adaptive Claude models and `thinking.budget_tokens` via Pi's default
  per-level budgets otherwise, both with `display: "summarized"`; mistral
  `reasoning_effort`). Covered by conformance item 20.
- Mistral `reasoning_effort` follows Pi (`mistral-conversations.ts:199-207`)
  for a reasoning row with a thinking map. An on-state level is clamped and
  sent as `map[level]`, or `"high"` when the map has no value for it. Off or
  unset sends `map.off`, and nothing when `off` is missing or `null`. A
  non-reasoning row sends nothing. A reasoning row without a map still sends
  the raw level, where Pi sends `prompt_mode: "reasoning"`; that is not ported.
  The built-in `mistral-small-latest` row is the one reasoning Mistral row
  (`high`, off `none`).

Tier 2 catalog construction (shipped 2026-06-03):

- `google-generative-ai`, `azure-openai-responses`, and `cloudflare-workers-ai`
  are catalog-constructed by `build_provider` with per-family endpoint
  composition: google builds `base_url/v1beta/models/{model}:generateContent`
  with the key as the `?key=` query param (no auth header); azure normalizes the
  base to Pi's `/openai/v1` surface and composes
  `{normalized_base}/responses?api-version={api_version}` (default `v1`) with the
  deployment as the body `model` field, the `api-key` header, and the Responses
  `reasoning.effort` thinking shape;
  cloudflare substitutes `{ENV}` placeholders (e.g. `{CLOUDFLARE_ACCOUNT_ID}`)
  into the `base_url` — failing closed if a referenced var is unset, matching
  Pi's `resolveCloudflareBaseUrl` — appends `/chat/completions`, sends the
  resolved key as `Authorization: Bearer`, and uses the OpenAI-compatible
  top-level `reasoning_effort`. `{ENV}` base-URL substitution is implemented in
  `resolve_construction`. google's `thinkingConfig` shape is now injected
  per-model: a `thinkingLevel` enum for Gemini 3 Pro/Flash and Gemma 4, a
  `thinkingBudget` token count for the Gemini 2.5 family (`includeThoughts: true`
  when thinking is on), and a per-model *disabled* config (no `includeThoughts`)
  when a reasoning-capable model runs with thinking off/unset, matching Pi's
  `google.ts`. The effort comes from the existing `reasoning_effort`/
  `thinking_disabled` resolution; the adapter owns the per-family wire shape.
  Covered by conformance item 21.

Tier 3 catalog construction (shipped 2026-06-03):

- `amazon-bedrock` and `google-vertex` are catalog-constructed by
  `build_provider`. Their auth (AWS SigV4 / GCP ADC OAuth token) and the
  region/project-derived endpoint stay self-resolved by the adapter from the
  environment — the api-key shape does not apply, so the resolved api key is not
  forwarded as a credential. Catalog construction injects model_id +
  provider_name + merged headers, plus thinking for bedrock (Bedrock Claude
  speaks the Anthropic body, so thinking is placed at the body top level:
  adaptive thinking — `thinking:{type:"adaptive"}` + `output_config.effort` — for
  the adaptive Claude models (Opus 4.6/4.7/4.8, Opus 5.x, Sonnet 4.6/5.x,
  Fable 5, per Pi's bedrock runtime `supportsAdaptiveThinking` list), and the
  `thinking.budget_tokens` path otherwise;
  both paths force `display:"summarized"` except on GovCloud targets).
  Custom bedrock headers are merged into the SigV4-signed request with the
  reserved `authorization`/`host`/`x-amz-*` set dropped so they cannot collide
  with the signing headers. Vertex thinking now ships too: catalog construction
  forwards the resolved `reasoning_effort`/`thinking_disabled` into the
  `google-vertex` adapter, which injects Pi's per-model
  `generationConfig.thinkingConfig` from `google-vertex.ts` (its
  `THINKING_LEVEL_MAP` variant) in both Express (api-key) and ADC (bearer) modes:
  a `thinkingLevel` enum for Gemini 3 Pro/Flash, a `thinkingBudget` token count
  otherwise (`includeThoughts: true` when on), and a per-model *disabled* config
  (no `includeThoughts`) when a reasoning model runs with thinking off/unset. It
  deliberately diverges from `google-generative-ai` in two places (matching
  `google-vertex.ts`): **no** `2.5-flash-lite` budget table — flash-lite falls
  into the `2.5-flash` branch (minimal `128`, not `512`) — and **no** Gemma 4
  special-casing (Gemma is not a Vertex Gemini model).
  Covered by conformance item 22.
- `openai-codex-responses` is not built through the generic Chat-Completions
  adapter: the total construction boundary builds it via
  `build_openai_codex_provider`, threading its settings-derived idle-timeout,
  retry, and `auto|sse|websocket` transport configuration through
  `ConstructionOptions` (whose defaults reproduce the built-in provider
  defaults), and its OAuth/SSE auth is fully self-contained. The timeout,
  bounded pre-event request/stream retry policy, and transport
  selection/fallback are live. `build_provider` is total and returns a provider
  for it (no `None` fallback).

Remaining adapter/product follow-ons:

- Vertex API-key auth has shipped: the vertex adapter now supports Pi's Vertex
  Express api-key mode alongside the existing ADC bearer path. When an api key
  resolves (runtime `--api-key`, stored key, or `GOOGLE_CLOUD_API_KEY`) and is not
  a placeholder/sentinel, the request goes to the global
  `https://aiplatform.googleapis.com/v1/publishers/google/models/{model}:generateContent`
  host (no project/location path segment) with the `x-goog-api-key` header,
  mirroring the `@google/genai` Express path that Pi's `createClientWithApiKey`
  drives. Catalog construction forwards the resolved key to the adapter (bedrock's
  is still not forwarded); the `<authenticated>` ambient sentinel and the
  `gcp-vertex-credentials` marker are rejected as express keys (placeholder
  pattern) and fall back to ADC, matching Pi's `resolveApiKey`. `google-vertex`
  is now available with either `GOOGLE_CLOUD_API_KEY` or ADC creds. Covered by
  conformance item 22 (22c/22e). Native service-account JWT signing for the ADC
  path remains a future extension.
- Claude output limit (`anthropic-messages` and Bedrock): a request asks for the
  row's `maxTokens`, thinking included, lowered only as far as `contextWindow`
  requires beside the input (Pi `clampMaxTokensToContext`: a margin of 4,096
  tokens or 15 % of the input), and to what the request's timeout leaves time
  for. These adapters do not stream, so the timeout covers the whole answer: at
  35 tokens a second, the default five minutes allow 10,500 tokens. Raise
  `httpIdleTimeoutMs` for longer answers. It never goes below 4,096, the fixed limit of
  earlier versions, unless the row's own limit is lower. A thinking budget
  leaves at least 1,024 tokens of the limit for the answer.
- Anthropic-messages adaptive thinking has shipped: the `anthropic-messages`
  adapter switches rows with `compat.forceAdaptiveThinking: true` (Pi's runtime
  gate; the built-in Opus 4.7+/5.x, Sonnet 5.x and Fable 5 rows carry it) to the
  adaptive `thinking: {type: "adaptive"}` + `output_config.effort` shape (`max`
  passes through), and keeps the `thinking.budget_tokens` path for other
  reasoning Claude models, including an unflagged custom `models.json` id. Both
  paths send `display: "summarized"` (Pi forces this; the adaptive models' API
  default is `"omitted"`). The id markers (Pi's generator predicate
  `isAnthropicAdaptiveThinkingModel`) decide only for a directly constructed
  adapter. The `minimal -> low` effort clamp is shared with the bedrock adapter,
  which matches Pi's own bedrock runtime marker list
  (`BEDROCK_ADAPTIVE_MODEL_MARKERS`). The bedrock adapter now also forces
  `display: "summarized"` on both its adaptive and budget thinking paths,
  omitting it only on GovCloud targets (configured region `us-gov-*`, or a model
  id starting `us-gov.` / `arn:aws-us-gov:`, whose Converse schema rejects the
  field), matching Pi's `isGovCloudBedrockTarget` carve-out.
- Explicit `thinking: {type: "disabled"}` has shipped for the
  `anthropic-messages` adapter: when a reasoning-capable Claude model is run with
  thinking off/unset, the request body now carries `thinking: {type: "disabled"}`
  (only `type`, no `display`/budget) rather than omitting the key, matching Pi's
  product path (`streamSimpleAnthropic` passes `thinkingEnabled: false` whenever
  the resolved level is falsy, and `buildParams` emits the disabled shape under
  `if (model.reasoning)`; anthropic.ts:746-748, 949-977). The model's
  reasoning-capability intent is threaded through `ResolvedConstruction`
  (`thinking_disabled`, computed from `spec.reasoning` and the raw off/unset
  level, mutually exclusive with `reasoning_effort`) into the adapter; an
  unsupported thinking level on a reasoning model stays out of the disabled
  branch (Pi treats that as still-thinking-and-clamp), and non-reasoning models
  still omit `thinking` entirely. A row that maps `off` to `null` (Fable 5,
  Opus 5, Opus/Sonnet 5.5) never gets the disabled shape (Pi's
  `map.off !== null` gate). The **bedrock** adapter is intentionally **not**
  changed: Pi's `buildAdditionalModelRequestFields` returns `undefined` (omits the
  thinking fields) when reasoning is off/unset or the model is non-reasoning
  (amazon-bedrock.ts:943-949) — it has no disabled shape — and pipy's bedrock
  adapter already omits `thinking` when no effort is resolved, so it is already
  Pi-correct.
- Tools loaded mid-conversation follow Pi `9e05370b2` (SYS1b): the next
  turn's system message declares them, and adapters for models with the
  mid-conversation flags load them in place (see
  [Mid-conversation system messages](#mid-conversation-system-messages)).
  Pi removed the older tool-result markers (`addedToolNames`) and
  `supportsToolReferences`; pipy did the same, so models without the flags
  receive the current tools as ordinary definitions.
- Azure URL/api-version parity has shipped: the azure adapter now matches Pi's
  `AzureOpenAI` SDK v1 surface. The default api-version is `v1` (overridable by
  `AZURE_OPENAI_API_VERSION`); Azure-host base URLs (`*.openai.azure.com`,
  `*.cognitiveservices.azure.com`) whose path is empty/`/`/`/openai` are
  normalized to `/openai/v1` (mirroring Pi's `normalizeAzureBaseUrl`); the
  request URL is `{normalized_base}/responses?api-version={api_version}` (the
  deployment is no longer a URL path segment); and the deployment name is carried
  as the body `model` field (Pi's `buildParams` sets `model: deploymentName`).
  Custom/non-Azure base URLs are respected verbatim. Covered by conformance
  item 21. The Azure config-source conveniences now match Pi's
  `resolveAzureConfig`/`resolveDeploymentName`: the base URL resolves from env
  `AZURE_OPENAI_BASE_URL` (trimmed) > a default base built from the resource name
  (`resource_name` field or env `AZURE_OPENAI_RESOURCE_NAME`, read verbatim) as
  `https://{name}.openai.azure.com/openai/v1` > the catalog/`models.json`
  `base_url` (Pi's `model.baseUrl`); the deployment resolves from the explicit
  `deployment` field > the `AZURE_OPENAI_DEPLOYMENT_NAME_MAP`
  (`modelId=deployment,...`) map keyed by `model_id` > `model_id` itself; and the
  api-version resolves from `AZURE_OPENAI_API_VERSION` or `v1`. The pipy-only
  `AZURE_OPENAI_ENDPOINT` env name was dropped for parity with Pi's
  `AZURE_OPENAI_BASE_URL`.

- OpenRouter reasoning off-state has shipped: for the `openai-completions`
  OpenRouter thinking format, a reasoning-capable model run with thinking
  off/unset now emits `reasoning: {effort: <off-value>}` to disable reasoning at
  the router rather than omitting the field, matching Pi's
  `thinkingFormat === "openrouter"` off branch (`openai-completions.ts:578-580`).
  The off value follows Pi's `thinkingLevelMap?.off ?? "none"` after the
  `!== null` gate: an absent `off` mapping emits `"none"` (the built-in OpenRouter
  reasoning rows, which carry no `thinking_level_map`), an explicit `null`/`None`
  off mapping suppresses the emission, and a string off mapping is emitted
  verbatim. The branch is gated on the model being reasoning-capable and the raw
  level being off/unset (not an unsupported clamped level, which Pi treats as
  still-thinking-and-clamp), mirroring the `anthropic-messages`
  `thinking: {type: "disabled"}` off-state gate. The on-state nested
  `reasoning: {effort: <level>}` emission is unchanged. Covered by conformance
  item 18 (18d). The full `detectCompat` port remains a separate follow-on.

- DeepSeek reasoning request shape has shipped: for the `openai-completions`
  `deepseek` thinking format, a reasoning-capable model emits a top-level
  `thinking: {type: "enabled"|"disabled"}` object — `enabled` when a level is
  active, `disabled` (a Pi-forced explicit disable, like the OpenRouter
  `effort:"none"` and anthropic `type:"disabled"` off-states) when thinking is
  off/unset — and additionally sends top-level `reasoning_effort` on the on-state
  when the model `supportsReasoningEffort`, matching Pi's `thinkingFormat ===
  "deepseek"` branch (`openai-completions.ts:565-570`). The format is resolved
  with Pi's `getCompat` precedence (explicit `compat.thinkingFormat` over the
  `deepseek`/`deepseek.com` provider/base-URL detection), and
  `supportsReasoningEffort` is resolved **independently** of `thinkingFormat`
  via Pi's `detectCompat` exclusion list (xAI/z.ai/Moonshot/Together/Cloudflare
  AI Gateway/Nvidia/ant-ling), so an explicit `thinkingFormat="deepseek"` on an
  excluded provider correctly omits `reasoning_effort`. The off-state is gated on
  the model being reasoning-capable and the raw level being off/unset (an
  unsupported clamped level emits neither, since pipy does not clamp — the same
  documented divergence as the OpenRouter path). Covered by conformance item 18
  (18h). The `requiresReasoningContentOnAssistantMessages` DeepSeek message transform and a
  full `detectCompat` port remain separate follow-ons.

- Together reasoning request shape has shipped: for the `openai-completions`
  `together` thinking format, a reasoning-capable model emits a top-level
  `reasoning: {enabled: true|false}` object — `enabled: true` when a level is
  active, `enabled: false` (a Pi-forced explicit disable, like the DeepSeek
  `type:"disabled"`, OpenRouter `effort:"none"`, and anthropic `type:"disabled"`
  off-states) when thinking is off/unset — and additionally sends top-level
  `reasoning_effort` on the on-state **only** when the model
  `supportsReasoningEffort`, matching Pi's `thinkingFormat === "together"` branch
  (`openai-completions.ts:586-594`). The format is resolved with Pi's `getCompat`
  precedence (explicit `compat.thinkingFormat` over the
  `together`/`api.together.ai`/`api.together.xyz` provider/base-URL detection,
  which Pi's `detectCompat` chain evaluates **before** `openrouter`), and
  `supportsReasoningEffort` is resolved **independently** of `thinkingFormat` via
  Pi's `detectCompat` exclusion list (which **includes** Together) — so an
  **auto-detected** Together model has `supportsReasoningEffort=false` and omits
  `reasoning_effort`, while an explicit `compat.supportsReasoningEffort=true` (or
  an explicit `thinkingFormat="together"` on a non-excluded provider) flips it on
  and adds `reasoning_effort`. The off-state is gated on the model being
  reasoning-capable and the raw level being off/unset (an unsupported clamped
  level emits neither, since pipy does not clamp — the same documented divergence
  as the DeepSeek/OpenRouter paths). Covered by conformance item 18 (18i). A full `detectCompat` port remains a separate follow-on.

- Z.ai (`zai`) reasoning request shape has shipped: for the `openai-completions`
  `zai` thinking format, a reasoning-capable model emits a single top-level
  boolean `enable_thinking` — `true` when a level is active, `false` (a Pi-forced
  explicit disable, like the DeepSeek `type:"disabled"`, Together
  `enabled:false`, OpenRouter `effort:"none"`, and anthropic `type:"disabled"`
  off-states) when thinking is off/unset — and emits **no** `reasoning_effort` at
  all, matching Pi's `thinkingFormat === "zai"` branch
  (`openai-completions.ts:556-557`). The format is resolved with Pi's `getCompat`
  precedence (explicit `compat.thinkingFormat` over the `zai`/`api.z.ai`
  provider/base-URL detection, which Pi's `detectCompat` chain evaluates **before**
  `together` and `openrouter` — a `zai` row on a together/openrouter base URL
  resolves to the `zai` shape). Unlike DeepSeek/Together, the `zai` branch never
  consults `supportsReasoningEffort` (so an explicit
  `compat.supportsReasoningEffort=true` does not add `reasoning_effort`). The
  off-state is gated on the model being reasoning-capable and the raw level being
  off/unset (an unsupported clamped level emits neither, since pipy does not clamp
  — the same documented divergence as the DeepSeek/Together/OpenRouter paths).
  Covered by conformance item 18 (18j). A full `detectCompat` port remains a separate follow-on.
- Qwen (`qwen` / `qwen-chat-template`) reasoning request shape has shipped: both
  are the same `enable_thinking` bare-boolean family as `zai`. For the
  `openai-completions` `qwen` thinking format a reasoning-capable model emits a
  single top-level boolean `enable_thinking` — `true` when a level is active,
  `false` (a Pi-forced explicit disable) when off/unset — and **no**
  `reasoning_effort`, matching Pi's `thinkingFormat === "qwen"` branch
  (`openai-completions.ts:558-559`). The `qwen-chat-template` format nests the same
  boolean in a `chat_template_kwargs` object alongside a constant
  `preserve_thinking: true` (`{enable_thinking, preserve_thinking: true}`,
  `openai-completions.ts:560-564`), also with no `reasoning_effort`. Unlike
  DeepSeek/Together the qwen branches never consult `supportsReasoningEffort` (an
  explicit `compat.supportsReasoningEffort=true` does not add `reasoning_effort`).
  Both are **explicit-compat-only** — Pi's `detectCompat` has no `qwen` rung, so
  they are reached only through an explicit `compat.thinkingFormat`; no
  provider/base-URL detection is added. The off-state is gated on the model being
  reasoning-capable and the raw level being off/unset (an unsupported clamped level
  emits neither, the same no-clamp divergence as the other completions paths).
  Covered by conformance item 18 (18k, 18l). A full `detectCompat` port remains a separate follow-on.
- ant-ling (`ant-ling`) reasoning request shape has shipped: for the
  `openai-completions` `ant-ling` thinking format a reasoning-capable model emits a
  nested `reasoning: {effort: <mapped>}` object **only** on the on-state, matching
  Pi's `thinkingFormat === "ant-ling"` branch (`openai-completions.ts:581-585`).
  The effort value is the **raw** `thinkingLevelMap[level]` lookup with **no**
  `?? level` fallback (unlike DeepSeek/Together/OpenRouter), so it is emitted only
  when that lookup is a string — a reasoning-capable ant-ling model with no
  `thinkingLevelMap` emits nothing. ant-ling is the only emitting completions
  variant with a fully **silent** off-state: off/unset emits neither `reasoning`
  nor `reasoning_effort` (the Pi branch is gated on `options.reasoningEffort`). It
  never consults `supportsReasoningEffort` (no top-level `reasoning_effort` is ever
  emitted, even though ant-ling is in Pi's `supportsReasoningEffort` exclusion
  list). The format is resolved with Pi's `getCompat` precedence (explicit
  `compat.thinkingFormat` over the `ant-ling`/`api.ant-ling.com` provider/base-URL
  detection, which Pi's `detectCompat` chain evaluates **after** `together` and
  **before** `openrouter` — so an ant-ling row on an openrouter.ai base URL
  resolves to the `ant-ling` shape). The dedicated branch consumes all
  ant-ling-format cases so a non-reasoning ant-ling model that declares a
  `thinkingLevelMap` does not leak a top-level `reasoning_effort` through the
  default branch. Covered by conformance item 18 (18m, 18n). A full `detectCompat` port remains a separate follow-on.
- String-thinking reasoning request shape has shipped: for the `openai-completions`
  `string-thinking` format, a reasoning-capable model emits a top-level string
  `thinking` field on both the on-state and off-state, matching Pi's
  `thinkingFormat === "string-thinking"` branch (`openai-completions.ts:595-601`).
  The on-state uses the mapped thinking value with the same `?? level` fallback as
  DeepSeek/Together/OpenRouter; the off-state uses `thinkingLevelMap.off ??
  "none"` after the `!== null` gate, so absent `off` emits `"none"`, explicit
  `null`/`None` suppresses the field, and a string off mapping is emitted
  verbatim. The branch never consults `supportsReasoningEffort` and never emits
  top-level `reasoning_effort`. It is **explicit-compat-only** — Pi's
  `detectCompat` has no `string-thinking` rung — so pipy adds only the
  request-shape branch and no provider/base-URL detection. A full `detectCompat`
  port remains a separate follow-on.


Recently shipped closeout wiring:

- `pipy run` (non-REPL one-shot) provider construction now
  routes through catalog construction via `_run_provider_for_selection`
  (`NativeReplProviderState.current_provider`), the same boundary as the REPL, so
  `--api-key`, `--thinking`, custom `models.json` providers, base URLs, headers
  and routing all reach the one-shot turn. As a result `pipy run` for a custom
  `openai-completions` provider (openrouter, ds4) now uses the catalog
  completions adapter rather than the legacy per-provider adapter — matching the
  REPL. `openai-codex` and `fake` are built by the total construction boundary
  (`build_openai_codex_provider`/`build_fake_provider`). Covered by conformance
  item 23.
- Startup CLI model resolution. The argparse `choices`
  constraint is removed from `--native-provider`, and launch-time
  `--native-provider`/`--native-model` resolve through the catalog via
  `resolve_cli_selection`/`default_selection_for(rows=...)`
  (`resolve_cli_model`): a custom `models.json` provider name is accepted, a bare
  `--native-model <ref>` resolves its provider (instead of `fake/<ref>`), a
  provider-only flag resolves the provider's default catalog model, and an
  unknown provider/model errors clearly — matching mid-session `/model`. The
  one-shot `pipy run` requires-an-explicit-model rule is preserved for built-in
  real providers. Covered by conformance item 24.

Current closeout sequence (all shipped 2026-06-03):

1. Wire non-completions API-family construction first. This extends the
   already-proven construction boundary while preserving adapter-specific
   request shapes. The gate captures deterministic fake requests per newly wired
   API family and asserts the selected model id, base URL, auth/header source,
   and provider-specific thinking/routing shape where applicable.
2. Move `pipy run` one-shot provider construction onto the same
   catalog-backed provider-state/construction boundary.
3. Route startup `--native-provider`/`--native-model` through
   `resolve_cli_model`, including custom `models.json` providers and bare
   provider/model references, and remove the argparse `choices` constraint that
   rejects custom providers at launch.

Other product follow-ons: live OAuth login orchestration for Anthropic/Copilot
(callback server / device-code prompting), adapter parity polish listed above,
and broader local-provider benchmarking. `/scoped-models` and `--models` Ctrl+P
live cycling ship through the settings/keybindings track.

This document defines the pipy target and partial shipped behavior for full
feature parity with Pi's provider/model catalog system. Before this track, pipy shipped
a small hardcoded static registry
(`pipy_harness.native.provider_registry.NATIVE_PROVIDER_REGISTRY`, ~13 provider
selections with one default model each). Pi has a broad built-in model catalog,
a `~/.pi/agent/models.json` custom provider/model override system with request
routing, subscription/OAuth auth (Anthropic, OpenAI Codex/ChatGPT, GitHub
Copilot), per-model thinking levels, `--list-models`, `--models` for Ctrl+P
scoped-model cycling, and a layered model-pattern matcher (`provider/id`,
`provider/id:level`, fuzzy substring, and glob).

Pipy should match Pi's user-facing capability through pipy-owned Python
boundaries. This is not a TypeScript port. It reuses the existing
`ProviderPort` / `ProviderRequest` / `ProviderResult` shapes and the
standard-library-first posture (urllib + stdlib `json`, mirroring the existing
adapters; no `httpx`, `boto3`, `anthropic`, or `google` SDK runtime
dependencies). The target is full Pi-equivalent capability, not a reduced
"metadata-first" subset of it. The only privacy constraint carried into this
track is the standard one every pipy surface already obeys: auth secrets and
tokens must never enter any session archive. That is not a divergence from Pi;
it is normal credential hygiene.

This is also a redesign direction for the hardcoded `ds4` provider. Pi has no
`ds4` built-in. ds4 is a local OpenAI-compatible server, and Pi already models
that exact case through `models.json` custom providers. The target reframes
`ds4` as a shipped `models.json` example/preset rather than a special-cased
built-in entry in the static registry.

## Sources

The reference behavior is taken from the local checkout at
`/Users/jochen/src/pi-mono`:

- `packages/coding-agent/src/core/model-registry.ts` — built-in + custom model
  load, `models.json` schema (TypeBox), provider/model overrides, deep merge,
  per-request auth/header resolution, dynamic `registerProvider`/`refresh`.
- `packages/coding-agent/src/core/model-resolver.ts` — `defaultModelPerProvider`,
  exact `provider/id` match, `provider/id:level` parsing, fuzzy substring +
  alias-vs-dated preference, glob scoping (`minimatch`), CLI `--provider`/
  `--model` resolution, initial-model priority, session restore fallback.
- `packages/coding-agent/src/core/auth-storage.ts` — `auth.json` credential
  store, runtime `--api-key` override, env-var fallback, OAuth token refresh
  with file locking, `AuthStatus` (the `models.json` `apiKey` is resolved by
  `ModelRegistry.getApiKeyAndHeaders` after the auth-store path, not via the
  auth-store fallback resolver under `includeFallback:false`).
- `packages/ai/src/env-api-keys.ts` — provider-specific env/ambient credential
  detection (AWS Bedrock profiles/IAM/bearer/ECS/IRSA, Vertex ADC, Azure,
  Cloudflare), beyond a single `<PROVIDER>_API_KEY` var.
- `packages/ai/src/oauth.ts` and `packages/ai/src/utils/oauth/`
  (`index.ts`, `anthropic.ts`, `github-copilot.ts`, `openai-codex.ts`,
  `device-code.ts`, `types.ts`) — built-in OAuth provider registry, Anthropic
  PKCE callback-server login, GitHub Copilot device-code login + per-model
  policy enable + `proxy-ep` base-URL extraction, OpenAI Codex (ChatGPT) PKCE.
- `packages/ai/src/providers/` — provider classes and auth/compat styles
  (`anthropic.ts`, `openai-responses.ts`, `openai-completions.ts`,
  `openai-codex-responses.ts`, `azure-openai-responses.ts`, `google.ts`,
  `google-vertex.ts`, `mistral.ts`, `amazon-bedrock.ts`, `cloudflare.ts`,
  `github-copilot-headers.ts`, `register-builtins.ts`).
- `packages/ai/src/models.ts`, `packages/ai/src/models.generated.ts` —
  `getProviders()`/`getModels()` and the generated built-in catalog (~900
  model rows across 30+ providers).
- `packages/ai/src/types.ts` — `Model<Api>` shape, `ThinkingLevel`,
  `ModelThinkingLevel`, `ThinkingLevelMap`, provider `compat` shapes.
- `packages/coding-agent/src/cli/args.ts` — `--provider`, `--model`,
  `--api-key`, `--thinking`, `--models`, `--list-models` parsing and help.
- `packages/coding-agent/src/cli/list-models.ts` — `--list-models` table.
- `packages/coding-agent/src/modes/interactive/interactive-mode.ts` —
  Ctrl+P scoped-model cycling and the interactive model selector.

Pipy-side mapping references:

- `src/pipy_harness/native/provider_registry.py` — legacy compatibility layer
  for provider-level facts still consumed while construction moves fully through
  the catalog.
- `src/pipy_harness/native/provider.py` — `ProviderPort`, streaming sinks.
- `src/pipy_harness/native/models.py` — `ProviderRequest`, `ProviderResult`,
  `ProviderToolCall`, `ProviderImageAttachment`.
- `src/pipy_harness/native/repl_state.py` — `NativeModelSelection`,
  `NativeModelOption`, `NativeReplProviderState`, `model_options()`,
  `select_model()`, `NativeDefaultsStore`.
- `src/pipy_harness/native/<provider>_provider.py` — the existing 13 adapters.
- `docs/harness-spec.md` (Native Runtime Bootstrap), `docs/pi-parity.md`
  (Provider/model catalog row), `docs/parity-criterion.md` (A-rows, ds4 note).

## Target Outcome

Pipy resolves provider/model selection through a pipy-owned model catalog that
is functionally equivalent to Pi's `ModelRegistry` + `model-resolver`:

- a broad built-in catalog of provider/model rows with real capability metadata
  (context window, max output, reasoning support, image input, per-model
  thinking-level map, default cost), loaded from a pipy-owned data table rather
  than the current one-default-per-provider registry;
- a `models.json` custom provider/model + override layer with request routing
  knobs, merged over the built-ins;
- a layered pattern matcher used identically by `--native-model`/`--provider`,
  the interactive `/model` selector, `--models` scoped cycling, and
  `--list-models`;
- per-model thinking levels parsed from `provider/id:level` and `--thinking`;
- subscription/OAuth auth for Anthropic (Claude Pro/Max), OpenAI Codex
  (ChatGPT), and GitHub Copilot, alongside API-key and env-var auth;
- `--list-models [search]`, an interactive `/model` selector, and `--models`
  Ctrl+P scoped cycling, all reading the same catalog;
- a refresh path so editing `models.json` or logging in/out updates the catalog
  without restarting the process.

`pipy run`, `pipy repl`, and the product-TUI `/model` selector all consume this
catalog through `NativeReplProviderState` and the
`ModelRuntime` construction boundary. Concrete adapters keep deciding how to
call their upstream API; the catalog only chooses *which* provider/model/auth
to construct and supplies the resolved request config.

The track may land in reviewed milestones, but the objective goal is full
Pi-equivalent catalog capability gated by the conformance script below.

## Built-In Catalog

Pi's built-in catalog (`models.generated.ts`, surfaced through
`getProviders()`/`getModels()`) is a large generated table: ~900 model rows
across 30+ providers, each row a `Model<Api>`:

```ts
interface Model<TApi> {
  id; name; api; provider; baseUrl;
  reasoning: boolean;
  thinkingLevelMap?: Partial<Record<"off"|"minimal"|"low"|"medium"|"high"|"xhigh", string|null>>;
  input: ("text"|"image")[];
  cost: { input; output; cacheRead; cacheWrite };
  contextWindow: number; maxTokens: number;
  headers?; compat?;
}
```

`defaultModelPerProvider` (model-resolver.ts) maps each known provider to its
default model id (e.g. `anthropic -> claude-opus-4-8`, `openai-codex ->
gpt-6.1-sol`, `openrouter -> moonshotai/kimi-k2.6` at Pi `1b347794e`). pipy's
`default_model_per_provider` and the provider registry defaults mirror it
exactly; `tests/test_native_model_currency.py` pins both.

Pipy target:

- Replace the one-default-per-provider `NATIVE_PROVIDER_REGISTRY` with a
  pipy-owned built-in catalog of `NativeModelSpec` rows. Each row mirrors the
  fields above as a frozen dataclass: `provider_name`, `model_id`,
  `display_name`, `api` (the adapter family: `openai-responses`,
  `openai-completions`, `anthropic-messages`, etc.), `base_url`, `reasoning`,
  `thinking_level_map`, `input` (`("text",)` / `("text","image")`),
  `cost` (`input`/`output`/`cache_read`/`cache_write`/`tiers`), `context_window`,
  `max_tokens`, optional `headers`, optional `compat`.
- Keep provider-level metadata (availability rule, `supports_tool_calls`,
  `auto_default`, `requires_model_for_run`, OAuth capability) on a
  `NativeProviderSpec` keyed by provider name; models reference their provider.
- Ship the catalog as a pipy-owned static data table (a generated
  `native/catalog_data.py` or a packaged JSON read at import time). It does not
  have to be byte-identical to Pi's generated table, but it must cover every
  provider pipy already implements (the A-rows in `parity-criterion.md`) and
  carry enough rows per provider that pattern matching, `--list-models`, and
  `/model` selection are useful (multiple aliases + dated versions per provider,
  not just one default).
- Keep a pipy-owned `default_model_per_provider` map (Pi's
  `defaultModelPerProvider` equivalent) used by initial-model selection and the
  per-provider fallback synthesis below.
- Each catalog row must map to exactly one existing `ProviderPort` adapter
  family. Adding catalog rows must not require a new adapter unless the row uses
  an API family pipy does not yet implement.

`DEFAULT_NATIVE_MODELS` and `SUPPORTED_NATIVE_PROVIDERS` are derived from the
catalog so existing callers in `cli.py`/`repl_state.py` keep working.

## Codemode Model Operations

Durable code mode's `models` functions read a typed catalog: the chat rows
of this catalog plus image and classifier rows of their own
(`catalog_types.py`, DE38a2). Only rows whose provider implements the
operation can be called:

| Operation | Provider | Registered rows | Transport |
| --- | --- | --- | --- |
| `models.classify` | `openrouter` | `~typesafe/jev-latest` (TypeSafe System One, text and image input) | `providers/system_one.py` (DE38b2) |
| `models.generate_images` | `openrouter` | `black-forest-labs/flux.2-pro`, `google/gemini-2.5-flash-image`, `google/gemini-3-pro-image`, `openai/gpt-5-image` | `providers/openrouter_images.py` (DE38b3) |

A chat row that accepts images is not an image-generation row, and no
other provider implements either operation. A script names its model by
provider and id against the typed catalog, so any other model fails its
lookup in the script before a request: a provider and id pair that no
catalog type lists raises the unknown-model error, a registered row of
any other type (a chat row, an image row passed to `classify`, a
classifier row passed to `generate_images`) the wrong-type error (both
`ValueError`). The error result `Provider <name> does not support
classification` (or `image generation`) answers only a typed row whose
provider has no transport, which the built-in catalog does not have (an
injected catalog can).
`models.json` has no `type` field, so a custom image or classifier row
cannot be configured. Both transports send exactly once (no retry),
refuse redirects and read the provider's credentials from the
environment, the auth store and `models.json`, never the session's
`--api-key`. `uv run python scripts/durable_codemode_models_probe.py`
calls each operation once when OpenRouter auth is configured and prints
only the operation, model and `stopReason` (on studio, 2026-12-12, both
were skipped: no OpenRouter auth). See the
[DE38 work order](specs/2026-12-09-durable-de38-slices.md#de38c2-decisions-2026-12-12).

## `models.json` Custom Provider/Model Overrides And Routing

Pi loads `~/.pi/agent/models.json` (path = `join(getAgentDir(), "models.json")`)
in `ModelRegistry.loadCustomModels`. It strips `//` line comments and trailing
commas, validates against a TypeBox schema, and merges the result over the
built-in catalog. Custom models win on `provider+id` conflicts; provider-level
and per-model overrides are deep-merged onto built-ins.

Pipy target: load a pipy-owned `models.json` from the existing config root
resolution used by skills/templates/commands
(`PIPY_CONFIG_HOME` -> `${XDG_CONFIG_HOME}/pipy` -> `~/.pipy` when present ->
`~/.config/pipy`), at
`<config>/models.json` (overridable for tests). Parse with stdlib `json` after a
comment/trailing-comma strip step that matches Pi's behavior and leaves string
literals untouched. Validate with a pipy-owned validator (dataclass + explicit
checks; no new dependency) that produces Pi-shaped, path-qualified error
messages, and surface load errors without discarding the built-in catalog (Pi
keeps built-ins when `models.json` fails).

### Schema

Top level is `{ "providers": { "<name>": ProviderConfig, ... } }`. Each
`ProviderConfig` (all fields optional unless noted):

- `name` — accepted by the schema but not used for provider display.
  `getProviderDisplayName()` resolves the label from dynamically registered
  providers, OAuth providers, then the built-in display-name map (model-
  registry.ts); a `models.json` `name` does not set it.
- `baseUrl` — provider base URL (override built-ins or define a custom server).
- `apiKey` — API key, an env-var name, or a `!command` value resolved at
  request time (see auth paths).
- `api` — adapter family for custom models (`openai-completions`,
  `openai-responses`, `anthropic-messages`, ...).
- `headers` — per-provider request headers (values may be env names/`!command`).
- `authHeader` — when true, send `Authorization: Bearer <apiKey>`.
- `compat` — provider-compat knobs (see below).
- `models` — array of custom `ModelDefinition` rows.
- `modelOverrides` — map of `modelId -> ModelOverride` applied to built-ins.

`ModelDefinition` (custom model): `id` (required), `name`, `api`, `baseUrl`,
`reasoning`, `thinkingLevelMap`, `input`, `cost`, `contextWindow`, `maxTokens`,
`headers`, `compat`. Defaults for local models: `input=["text"]`,
`reasoning=false`, `contextWindow=128000`, `maxTokens=16384`, zero cost.

`ModelOverride` (built-in override): every field optional and merged onto the
built-in row. `cost` is a partial merge (each sub-field falls back to the
built-in); `cost.tiers`, when present, replaces the row's tiers wholesale (Pi
`override.cost.tiers ?? model.cost.tiers`). `thinkingLevelMap` and `compat` are
deep-merged.

`cost` (custom model, all four rates required) and override `cost` may carry
`tiers`: an array of `{inputTokensAbove, input, output, cacheRead, cacheWrite}`
with every field required. Cost rates and tier numbers must be finite and
nonnegative: pipy reports anything else as a `models.json` error at load (Pi's
schema only requires numbers), because the session could not price it. The
session is priced from the resolved row with Pi's `calculateCost`; see
[Providers: Session cost](providers.md#session-cost).

`compat` is a union of three shapes mirroring Pi:

- OpenAI Completions compat: `supportsStore`, `supportsDeveloperRole`,
  `supportsReasoningEffort`, `supportsUsageInStreaming`, `maxTokensField`
  (`max_completion_tokens`|`max_tokens`), `requiresToolResultName`,
  `requiresAssistantAfterToolResult`, `requiresThinkingAsText`,
  `requiresReasoningContentOnAssistantMessages`, `thinkingFormat`
  (`openai`|`openrouter`|`together`|`deepseek`|`zai`|`qwen`|`qwen-chat-template`|`ant-ling`),
  `cacheControlFormat` (`anthropic`), `openRouterRouting`,
  `vercelGatewayRouting`, `supportsStrictMode`, `supportsLongCacheRetention`.
- OpenAI Responses compat: `sessionAffinityFormat`
  (`openai`|`openai-nosession`|`openrouter`), `supportsLongCacheRetention`,
  `supportsExplicitPromptCacheMode` (all read by the openai-responses adapter;
  see [providers.md](providers.md#openai-prompt-caching)).
- Anthropic Messages compat: `supportsEagerToolInputStreaming`,
  `supportsLongCacheRetention`, `sendSessionAffinityHeaders`,
  `supportsCacheControlOnTools`, `forceAdaptiveThinking`,
  `supportsMidConvoSystemMessages`, `supportsMidConvoToolChanges`.
- Mid-conversation system messages on the other APIs:
  `supportsMidConvoSystemMessages` everywhere Pi reads it, plus
  `supportsAdditionalTools`, `supportsToolSearch` and `supportsDeveloperRole`
  (Responses, Azure, Codex) and `supportsMidConvoToolAdditions` and
  `supportsDeveloperRole` (Chat Completions, Cloudflare).

### Routing

`openRouterRouting` and `vercelGatewayRouting` are request-routing preference
objects merged into `compat`:

- OpenRouter routing: `allow_fallbacks`, `require_parameters`,
  `data_collection` (`deny`|`allow`), `zdr`, `enforce_distillable_text`,
  `order`, `only`, `ignore`, `quantizations`, `sort` (string or `{by, partition}`),
  `max_price` (`{prompt, completion, image, audio, request}`),
  `preferred_min_throughput`, `preferred_max_latency` (number or percentile
  cutoffs `{p50,p75,p90,p99}`).
- Vercel AI Gateway routing: `only`, `order`.

Pipy target: store these as nested dataclasses on the resolved model's `compat`
and forward them to the relevant adapters in the request body using each
provider's own request shape (openai-completions.ts): OpenRouter routing is sent
as the top-level `provider` param (`params.provider = openRouterRouting`, gated
on an `openrouter.ai` base URL), while Vercel AI Gateway routing is sent as
`params.providerOptions = { gateway: { only, order } }` (gated on an
`ai-gateway.vercel.sh` base URL) — it is not a `provider` block. The current
OpenRouter adapter does not send routing; this track wires it so that a
`models.json` routing block reaches the request. Routing is provider-config and
is never archived.

### Merge And Validation Rules

Match Pi's `loadModels`/`mergeCustomModels`/`validateConfig`:

1. Load built-ins, then apply provider-level overrides (`baseUrl`, `compat`)
   and per-model overrides (deep merge) to built-in rows.
2. Merge custom `models` by `provider+id` (custom replaces built-in on
   conflict, otherwise appends).
3. Let OAuth providers mutate their rows after merge (e.g. GitHub Copilot
   rewrites `baseUrl` from the token's `proxy-ep`; see auth paths).
4. Validation: an override-only provider config (no `models`) must specify at
   least one of `baseUrl`, `headers`, `compat`, or `modelOverrides`. A
   non-built-in provider that defines custom `models` requires `baseUrl` and
   `apiKey`. Built-in providers may define custom models without `baseUrl`/
   `apiKey`/`api` (inherited from built-in defaults). Each custom model needs an
   `api` resolvable at model/provider/built-in level; `contextWindow`/`maxTokens`
   must be positive when present.

### ds4 As A `models.json` Example

`ds4` should stop being a special-cased built-in registry entry. Pi has no
`ds4`. ds4 is a local OpenAI-compatible Chat Completions server, exactly the
case `models.json` custom providers exist for. Reframe it as:

- a documented `models.json` example a user can paste, e.g. a `ds4` provider
  with `api: "openai-completions"`,
  `baseUrl: "http://127.0.0.1:8000/v1"` (overridable),
  and a `deepseek-v4-flash` model with `reasoning`/`input`/`contextWindow` set
  for the q2-imatrix target, plus `supports_tool_calls` semantics via the
  catalog/provider-spec layer. Because `validateConfig()` requires both
  `baseUrl` and `apiKey` for a non-built-in provider that defines custom
  `models` (model-registry.ts), the ds4 preset must include `apiKey` even though
  the local server is keyless — use a placeholder/dummy value (e.g.
  `"apiKey": "local"`); the local server ignores it;
- optionally a shipped preset file pipy can install on request, so the daily
  workflow is unchanged while the registry stops carrying a Pi-divergent
  built-in.

The `PIPY_DS4_BASE_URL`/`PIPY_DS4_API_KEY` env path may stay as a convenience
shim that synthesizes the same `models.json`-style entry, but the canonical
model is "ds4 is a custom provider", not "ds4 is built in".

## Model-Pattern Matching

Pi's matcher (`model-resolver.ts`) is layered. Pipy must reproduce all layers
through pipy-owned helpers operating over catalog rows.

1. Exact reference match (`findExactModelReferenceMatch`): case-insensitive
   match on `provider/id`; if exactly one, return it; if ambiguous, reject. Then
   split on first `/` into `provider` + `id` and match both; then bare-`id`
   match (ambiguous bare ids across providers are rejected).
2. `provider/id:thinking-level` parsing (`parseModelPattern`): try the full
   pattern as a model first via `tryMatchModel` — note this already includes the
   fuzzy substring step below, not just an exact lookup, so ids containing colons
   such as OpenRouter `model:exacto` match before any colon split. On no match,
   split on the *last* colon: if the suffix is a valid thinking level
   (`off`/`minimal`/`low`/`medium`/`high`/`xhigh`), recurse on the prefix and
   attach the level; if the suffix is invalid, in scope mode warn and use the
   default level, in strict CLI mode (`allowInvalidThinkingLevelFallback:false`)
   `parseModelPattern` returns no model. Strict mode is *not* a guaranteed
   failure for the overall CLI resolution, though: when a provider is known,
   `resolveCliModel` then synthesizes a per-provider fallback model whose id
   includes the unmatched `:suffix` via `buildFallbackModel` (model-resolver.ts),
   with a warning.
3. Fuzzy substring (the second half of `tryMatchModel`): when the exact
   reference match misses, filter rows whose `id` or `name` contains the pattern
   (case-insensitive). This fuzzy step runs as part of the "try the full pattern
   as a model" call in step 2, before any colon split. Prefer aliases (ids
   without a `-YYYYMMDD` date suffix and not `-latest`... actually `-latest`
   counts as an alias) over dated versions; among aliases pick the highest by
   reverse `localeCompare`; otherwise pick the latest dated version.
4. Glob scoping (`resolveModelScope` for `--models`): when a pattern contains
   `*`, `?`, or `[`, optionally strip a trailing `:level`, then glob-match
   against both `provider/id` and bare `id` (case-insensitive, fnmatch-style),
   collecting all unique matches. Non-glob patterns go through the
   exact/level/fuzzy path. Unmatched patterns warn and are skipped.
5. CLI resolution (`resolveCliModel`): build a case-insensitive provider map
   from *all* catalog rows (not just authed ones, so `--api-key` first-time
   setup works); honor `--provider` + `--model`; infer provider from a
   `provider/...` prefix when `--provider` is absent; prefer the provider
   interpretation over an id that literally contains a slash; on no match within
   an inferred provider, fall back to a full-string id match across all rows;
   and synthesize a per-provider fallback model (clone the provider default,
   replace `id`/`name`) when a provider is known but the specific id is not
   found, with a warning. Strict mode (`allowInvalidThinkingLevelFallback:
   false`) is used for CLI `--model` so an invalid `:suffix` does not silently
   resolve a neighbor model inside `parseModelPattern`; instead, when a provider
   is known, the unmatched id (suffix included) becomes a synthesized fallback
   custom model. CLI resolution only errors when no provider is known and no
   match is found.

Pipy target: implement helpers (`find_exact_model_reference`,
`parse_model_pattern`, `resolve_model_scope`, `resolve_cli_model`) returning a
`ScopedModel`/`ParsedModelResult` analogue (`model`, `thinking_level`,
`warning`, `error`). Use `fnmatch` (stdlib) for globs (`minimatch` analogue,
case-insensitive). These helpers are the single matching surface for
`--native-model`/`--native-provider`, `/model <ref>`, the `/model` selector,
`--models` cycling, and `--list-models` filtering.

## Thinking Levels

The thinking-level vocabulary is split across packages. In
`packages/ai/src/types.ts`, `ThinkingLevel = minimal|low|medium|high|xhigh`
(no `off`), and `ModelThinkingLevel = "off" | ThinkingLevel` adds `off`. The
coding-agent / agent-core CLI surface (`args.ts`) uses the six-value set
*including* `off`: `off|minimal|low|medium|high|xhigh`. Each model carries an
optional `thinkingLevelMap` mapping a level to the provider-specific reasoning
value (or `null` to disable). The actually-supported levels for a given model
are computed/clamped per model from that map (packages/ai/src/models.ts); in
particular `xhigh` is only available when the model maps it. `--thinking
<level>` sets the session default; `provider/id:level` sets a per-selection
level; `DEFAULT_THINKING_LEVEL` applies otherwise. `args.ts` validates the
six-value set and warns on invalid input. Pipy already has a `reasoning_sink`
and renders italic reasoning text; the native session already records a
`thinking_level_change` entry (see `docs/session-tree.md`).

Pipy target:

- Add a `--thinking` flag to `pipy run`/`pipy repl` validated against the same
  six values, warning (not failing) on invalid input.
- Carry the active thinking level on the model selection / request so adapters
  that support reasoning map it through the model's `thinking_level_map` to the
  upstream reasoning parameter (`reasoning_effort`, Anthropic adaptive thinking
  budget, etc.). Clamp the level to what the model actually maps (mirroring
  packages/ai/src/models.ts); `off`/unsupported models ignore it, and `xhigh` is
  only honored when the model maps it.
- Parse `:level` in `/model` and `--native-model` via the matcher above.
- Persist the selected level in `NativeDefaultsStore` and the native session
  `thinking_level_change` entry (already specified) so resume restores it.
- A thinking hotkey/cycle in the TUI is a follow-on UI nicety, not a catalog
  prerequisite.

## Subscription / OAuth Auth Paths

Pi resolves per-request auth in `ModelRegistry.getApiKeyAndHeaders` (model-
registry.ts). It first calls `authStorage.getApiKey(provider, {includeFallback:
false})`, which inside `AuthStorage.getApiKey` (auth-storage.ts) tries the
runtime `--api-key` override, then the `auth.json` api_key, then the `auth.json`
OAuth token (auto-refreshed on expiry under a file lock), then the env var —
with `includeFallback:false` it does not consult the auth-storage fallback
resolver. Only if that returns nothing does the registry fall back to the
provider's `models.json` `apiKey` from `providerRequestConfigs`. In other words
the `models.json` key is resolved by the registry after the auth-storage path,
not via the `AuthStorage` fallback resolver. `models.json` `apiKey` values may
be literal keys, env-var names, or `!command` values (resolved at request time (see [credential command limits](providers.md#credential-command-helpers)),
never archived). The built-in OAuth registry
(`oauth.ts`) holds three providers, each implementing
`login`/`refreshToken`/`getApiKey`/optional `modifyModels`:

- Anthropic (Claude Pro/Max): PKCE authorization-code flow with a local
  callback server (binds `127.0.0.1`, port `53692`) and redirect URI
  `http://localhost:53692/callback`, manual-paste fallback for the redirect URL,
  token exchange at `platform.claude.com/v1/oauth/token`, refresh support,
  expiry stored with a 5-minute safety margin (anthropic.ts).
- GitHub Copilot: device-code flow against `github.com` (or an enterprise
  domain), then a Copilot token exchange; the model list
  (`/models`, `X-GitHub-Api-Version: 2026-06-01`) yields `availableModelIds`,
  and login enables each still-unconfigured model via the
  `/models/<id>/policy` endpoint; `toAuth` derives each request's base URL from
  the token's `proxy-ep=...` claim (else `copilot-api.<enterprise>`, else the
  individual endpoint); `filterModels` limits available rows to
  `availableModelIds`; Copilot editor headers are required. (Pi `4df157433`
  no longer uses `modifyModels` for Copilot.)
- OpenAI Codex (ChatGPT): PKCE flow (already implemented in pipy as a separate
  provider with its own auth state). Unlike Anthropic/Copilot, Codex stores
  expiry as `Date.now() + expires_in*1000` with no 5-minute safety margin
  (openai-codex.ts); do not assume a margin or a locked-refresh-with-margin path
  for Codex.

`getProviderAuthStatus`/`getAuthStatus` report whether/how a provider is
configured (`stored`, `runtime`, `environment`, `fallback`, `models_json_key`,
`models_json_command`) without executing `!command` values or refreshing
tokens. `isUsingOAuth` flags subscription-backed models.

Pipy target:

- Keep the existing OpenAI Codex OAuth provider and its
  `${PIPY_AUTH_DIR:-~/.local/state/pipy/auth}/openai-codex.json` state.
- Add a pipy-owned auth store and a small OAuth provider registry with the same
  three built-ins, all stdlib-only (urllib + `http.server` for the local
  callback server + stdlib `json`/`base64`/`hashlib` for PKCE/JWT-claim
  extraction), modeled on the Pi flows above. Anthropic uses a local callback
  server with manual-paste fallback; GitHub Copilot uses device-code +
  per-model policy enable + a per-request `proxy-ep` base URL.
- Resolve per-request auth/headers with Pi's priority order (the auth-store
  path first, then the registry-level `models.json` key): runtime `--api-key`
  -> stored api_key -> stored OAuth (refresh on expiry, owner-only file, lock to
  avoid concurrent-refresh races) -> env var, and only if all of those miss, the
  provider's `models.json` `apiKey` (literal/env-name/`!command`) resolved by the
  catalog layer rather than the auth store. Support `authHeader` (send
  `Authorization: Bearer`) and merged per-provider/per-model headers.
- Add a pipy `AuthStatus` analogue with the same source labels and the same
  rule that status checks never execute `!command` values or refresh tokens.
- Expose login/logout for all three OAuth providers through the existing
  `pipy auth <provider> login/logout` command and the in-shell `/login`/
  `/logout` boundary (which already exist for openai-codex), with interactive
  output rendered only on the live terminal and never archived.
- `getAvailable()` analogue: a model is available when its provider has
  configured auth (stored/env/runtime/`models.json` key) — the existing
  availability gate, extended to consult the auth store and `models.json` keys,
  not just env vars. The `/model` selector and `--list-models` use this.
- Provider-specific ambient/env credentials matter beyond simple API-key env
  vars (env-api-keys.ts). The availability gate must honor these
  provider-specific sources, not just a single `<PROVIDER>_API_KEY`:
  - Amazon Bedrock: `AWS_PROFILE`, `AWS_ACCESS_KEY_ID` + `AWS_SECRET_ACCESS_KEY`,
    `AWS_BEARER_TOKEN_BEDROCK`, ECS task-role URIs
    (`AWS_CONTAINER_CREDENTIALS_RELATIVE_URI`/`_FULL_URI`), and IRSA
    (`AWS_WEB_IDENTITY_TOKEN_FILE`).
  - Google Vertex: an explicit API key (`GOOGLE_CLOUD_API_KEY`) *or*
    Application Default Credentials. The ADC path counts as available only when
    ADC credentials exist (`GOOGLE_APPLICATION_CREDENTIALS`, else the default
    ADC path) *and* a project (`GOOGLE_CLOUD_PROJECT` or `GCLOUD_PROJECT`) *and*
    a location (`GOOGLE_CLOUD_LOCATION`) are set — all three are required.
  - Azure OpenAI: availability is determined only by `AZURE_OPENAI_API_KEY`. The
    endpoint/resource configuration is resolved later by the provider, not by
    the auth-availability check.
  - Cloudflare: availability is determined only by `CLOUDFLARE_API_KEY`. The
    account/gateway ids are substituted later (in `resolveCloudflareBaseUrl`),
    not checked by auth availability.
  pipy's existing `availability` rules already encode several of these
  (`env-all`/`env-google-vertex`); this track keeps and extends them so the
  ambient-credential providers report availability correctly rather than
  appearing unconfigured.

The `pipy-session` archive surfaces (JSONL, Markdown, catalog/search/inspect)
are metadata-only: prompts, model output, and tool payloads never reach them.
The headless automation surfaces emit real conversation content, so
metadata-first redaction does not apply to them: `--mode json` and `--mode rpc`
are full-event transports that deliberately emit prompts, tool arguments, tool
results, and model output, while `--print`/`-p` prints the one-shot final
assistant text only (see `docs/automation-rpc.md`).

What is withheld from *every* surface — the archive, the full-event transports,
and the one-shot print — is credential material: secrets, tokens, refresh
tokens, authorization URLs, PKCE verifiers, and `Authorization` headers. This is
the standard credential-hygiene rule, not a capability reduction.

## `--list-models` And `/model` Selector Data

Pi's `--list-models [search]` prints a sorted table of *available* models
(provider, model, context, max-out, thinking yes/no, images yes/no), optionally
fuzzy-filtered by the search term over `provider id`, with a leading warning if
`models.json` failed to load and a guidance message when no models are
available. The interactive selector and Ctrl+P cycling read the same
`getAvailable()` rows.

Pipy target:

- Add `--list-models [search]` to the CLI: print the same column set sorted by
  provider then id, fuzzy-filtered by the optional search term over
  `provider id`, with the same `models.json`-error warning and
  no-models-available guidance. Output goes to stdout and exits; it runs no
  provider turn.
- The product-TUI `/model` selector
  (`TerminalUi.run_model_selector` over `model_options()`) reads the
  full catalog with availability state and reasons. The existing selector
  already gates unavailable/non-tool-capable providers; this track widens
  `model_options()` from one-default-per-provider to the full catalog, with the
  same availability gate, the same context-clear/rebind on a successful choice,
  and `:level` support in `/model <ref>`.
- `NativeModelOption` carries enough capability metadata (context window,
  reasoning, image input) to render Pi-equivalent rows.

Architecture ownership note (2026-07-20): the local `/model`,
`/scoped-models`, `/login`, and `/logout` grammar now enters the product through
exact typed outcomes in `native.coding.commands`, including a usage-aware footer
policy and full-content control argument. Catalog resolution, availability,
OAuth/auth stores, provider construction, scoped settings, selector UI, live
provider/usage rebinding, and diagnostics remain in their existing product
owners. This extraction changes no catalog/auth behavior and adds no credential
or command-content archive projection.

## `--models` Scoped-Model Cycling

Pi's `--models <patterns>` takes a comma-separated list of patterns (globs and
fuzzy, each with optional `:level`), resolved via `resolveModelScope` into the
session's `scopedModels`. Ctrl+P cycles forward/backward through the scoped set
(or, with no scope, all available models); each scoped entry may pin a thinking
level. `findInitialModel` prefers the first scoped model when not
continuing/resuming.

Pipy target:

- Add `--models <patterns>` to `pipy run`/`pipy repl`, split on commas and
  trimmed, resolved through `resolve_model_scope` into a session-scoped ordered
  list of `(selection, thinking_level)`.
- Add forward/backward cycling (Ctrl+P or a documented keybinding) in the
  product TUI over the scoped set, falling back to the full available set when
  no scope is set, with a "only one model" notice when the set has one entry.
  Cycling rebinds the live provider/model (and pinned level) exactly like a
  `/model` switch: availability gate, conversation kept on success, footer/status
  refresh, no provider turn during selection.
- Initial-model selection honors the first scoped model (when not
  continuing/resuming) ahead of saved defaults, matching `findInitialModel`.

## Model-List Update / Refresh Machinery

Pi's `ModelRegistry.refresh()` clears request configs, resets dynamic
API/OAuth registrations, reloads `models.json` + built-ins, and reapplies
dynamically registered providers; `registerProvider`/`unregisterProvider`
support extension-registered providers and trigger a refresh.

Pipy target:

- A `refresh()` on the pipy catalog that reloads `models.json` + built-ins and
  reapplies OAuth-driven model mutations (e.g. Copilot base-URL rewrite after a
  fresh login). Triggered after `/login`/`/logout` and after a documented
  `models.json` reload command, so a mid-session credential or config change
  updates `/model`, `--list-models`-equivalent surfaces, and availability
  without restarting.
- Dynamic extension-provider registration now has the first product wiring:
  Python `ExtensionProvider` rows are applied over the active catalog for the
  current run, construct through the registered factory, and are recomputed on
  `/reload`. OAuth-provider registration and richer override-only extension
  controls remain future extension/API work.

## Invariants

- Pipy-owned Python boundaries. This is a capability match, not a TypeScript
  port. Reuse `ProviderPort`, `ProviderRequest`, `ProviderResult`,
  `ProviderToolCall`, and `ProviderImageAttachment`; do not invent a parallel
  request shape.
- Stdlib only, no new runtime dependencies. Use `urllib` + stdlib `json`
  (mirroring the existing adapters), `fnmatch` for globs, `http.server` for the
  OAuth callback server, and `hashlib`/`hmac`/`base64` for PKCE/SigV4/JWT-claim
  work. No `httpx`, `boto3`, `anthropic`, `google` SDK, `minimatch`, `typebox`,
  or `proper-lockfile`.
- Full Pi-equivalent capability is the goal. Do not carry a reduced
  "metadata-first" subset as the target. Every catalog/auth/selection feature Pi
  exposes is in scope.
- The only privacy constraint is credential hygiene: api keys, OAuth
  access/refresh tokens, PKCE verifiers, authorization URLs, `!command` values,
  and `Authorization` headers must never enter any session archive surface.
  This is standard, not a divergence; model ids, provider names, thinking
  levels, availability state, and capability metadata are safe and may be shown
  and recorded.
- ds4 is a `models.json` custom provider, not a special-cased built-in. The
  static registry must not carry a Pi-divergent `ds4` built-in row.
- `models.json` load failures degrade gracefully: keep the built-in catalog,
  surface a path-qualified error, never crash startup.
- Adding catalog rows must not require a new adapter unless the row uses an API
  family pipy does not implement; catalog rows map onto existing adapters.
- Concrete adapters keep deciding how to call their upstream API; the catalog
  only resolves which provider/model/auth/routing to use.
- Availability and matching helpers are deterministic and side-effect-free
  (no provider turn, no tool call, no network) except for explicit OAuth
  login/refresh, which is gated behind `/login`/`auth`.

## Implementation Milestones

The track may land in reviewed slices, but the objective goal is the full
Pi-equivalent catalog. Work is complete only when the conformance gate proves
both the catalog/helper layers and the real product provider-construction /
request paths.

1. Built-in catalog data model: replace one-default-per-provider with
   `NativeModelSpec` rows + `NativeProviderSpec` provider metadata + a
   pipy-owned `default_model_per_provider`; derive `DEFAULT_NATIVE_MODELS`/
   `SUPPORTED_NATIVE_PROVIDERS`; cover every implemented provider with multiple
   rows; keep existing callers working.
2. Pattern matcher: `find_exact_model_reference`, `parse_model_pattern`
   (incl. `provider/id:level`, colon-in-id handling, strict vs scope mode),
   fuzzy alias-vs-dated preference, `resolve_model_scope` globs (`fnmatch`),
   `resolve_cli_model` (provider inference, per-provider fallback synthesis).
   Route mid-session `/model <ref>` through it. Startup
   `--native-model`/`--native-provider` routing is still a closeout slice.
3. `models.json` loader: config-root resolution, comment/trailing-comma strip,
   stdlib parse, pipy-owned schema validation with path-qualified errors,
   provider/model override deep-merge, custom-model merge by `provider+id`,
   graceful degradation, `refresh()`.
4. Routing + compat: nested routing/compat dataclasses, merged onto resolved
   models, forwarded to OpenRouter/gateway/OpenAI-completions/Anthropic adapters
   as request config.
5. Thinking levels: `--thinking` flag, `:level` parsing wired to the matcher,
   per-model `thinking_level_map` mapping in adapters, persistence in defaults +
   `thinking_level_change` session entry.
6. Auth resolution: pipy auth store + per-request auth/header resolution with
   Pi's priority order, `authHeader`, `models.json` key/env/`!command` fallback,
   `AuthStatus` with source labels, availability gate extended to consult it.
7. OAuth subscription providers: stdlib OAuth registry with Anthropic
   (callback-server PKCE + manual paste), GitHub Copilot (device-code +
   per-model policy enable + per-request `proxy-ep` base URL), and the existing
   OpenAI Codex flow; `/login`/`/logout`/`pipy auth` for all three; refresh on
   expiry under a lock.
8. `--list-models [search]`: sorted, fuzzy-filtered table with capability
   columns, `models.json`-error warning, no-models guidance.
9. `/model` selector over the full catalog with availability/reasons,
   `:level` support, context-clear/rebind, no provider turn.
10. `--models` scoped cycling: scope resolution, Ctrl+P forward/backward,
    pinned levels, initial-model preference for the first scoped model.
    **Shipped through the settings/keybindings track.**
11. ds4 reframe: remove the special-cased built-in `ds4` registry row, ship a
    documented `models.json` ds4 example/preset, keep the env-var convenience
    shim as a synthesized custom-provider entry.
12. Refresh + dynamic registration wiring: catalog `refresh()` after
    login/logout and a `models.json` reload command so mid-session changes take
    effect, plus a `register_provider`/`unregister_provider` boundary on the
    catalog mirroring Pi's `registerProvider`/`unregisterProvider` (full
    replacement, override-only, OAuth registration). The extension-facing API
    that drives this boundary is specified in `docs/extension-api.md`; the
    underlying registry capability ships here.
    **Shipped for Python extension provider rows; OAuth-provider registration
    and richer extension override controls remain follow-ons.**
13. Product provider-construction wiring for the OpenAI-compatible Chat
    Completions family: construct real provider adapters from the selected
    `NativeModelSpec` and resolved request config, including custom
    `models.json` providers, `baseUrl`, headers, `authHeader`, routing,
    runtime/stored/env auth, mapped thinking levels, and direct `/model <ref>`
    through the shared resolver. **Shipped 2026-06-03** and covered by
    conformance item 18 with fake HTTP.
14. Product provider-construction wiring for non-completions API families,
    extending the same boundary with per-family request-shape assertions for
    auth, headers, base URL/model id, and mapped thinking where supported.
    - Tier 1 (`anthropic-messages`, `openai-responses`, `mistral`): pure
      api-key + endpoint adapters. **Shipped 2026-06-03**, conformance item 20.
    - Tier 2 (`google-generative-ai`, `azure-openai-responses`,
      `cloudflare-workers-ai`): template/composed endpoints + multi-part auth
      (`{ENV}` base-URL substitution). **Shipped 2026-06-03**, conformance
      item 21.
    - Tier 3 (`amazon-bedrock`, `google-vertex`): IAM/SigV4/OAuth auth that does
      not fit the api-key shape — auth + region/project endpoint stay
      env-resolved; construction injects model id + headers + thinking (bedrock
      Anthropic budget; vertex thinking deferred). `openai-codex-responses`
      receives its settings-derived `RetryPolicy` through the construction
      boundary's `ConstructionOptions`.
      **Shipped 2026-06-03**, conformance item 22.
15. One-shot construction: make `pipy run` use the catalog-backed construction
    boundary instead of `_adapter_for`, preserving existing text/stream/json
    output contracts while honoring custom providers, runtime auth, base URLs,
    headers, routing, and thinking. **Shipped 2026-06-03** via
    `_run_provider_for_selection` (`current_provider`), conformance item 23.
16. Startup CLI resolution: route launch-time `--native-provider` and
    `--native-model` through `resolve_cli_model`, including custom
    `models.json` providers and bare provider/model refs; remove argparse
    `choices` that reject custom providers; keep the legacy
    `--native-provider ds4` shim only as a compatibility bridge.
    **Shipped 2026-06-03** via `resolve_cli_selection` /
    `default_selection_for(rows=...)`, conformance item 24.

## Verification Plan

Add one top-level deterministic conformance gate and make it the implementation
source of truth:

```sh
uv run python scripts/parity_checks/provider_catalog_conformance.py --json
```

The conformance script drives the catalog and product provider-construction
paths with deterministic fixtures (a temp config root, a temp `models.json`, a
fake auth store, fake HTTP transports, no network) and fails unless the covered
capability set works. The current landed gate covers items 1-25, including the
Chat-Completions product path, non-completions product paths, one-shot
construction, startup resolution, extension-provider catalog wiring, and
archive secret checks. It must verify:

1. the built-in catalog loads with multiple rows per implemented provider and
   real capability metadata (context window, max out, reasoning, image input,
   thinking-level map);
2. exact `provider/id` matching, ambiguity rejection, and bare-id matching;
3. `provider/id:level` parsing including colon-in-id models (matched via the
   fuzzy `tryMatchModel` step before any colon split), plus the strict-CLI vs
   scope-mode behavior on an invalid `:suffix`: scope mode warns and uses the
   default level; strict CLI mode does not resolve a neighbor inside
   `parseModelPattern`, but `resolveCliModel` synthesizes a per-provider fallback
   custom model (suffix included) when a provider is known, and only errors when
   no provider is known and nothing matches;
4. fuzzy substring matching with alias-over-dated preference;
5. glob scoping over `provider/id` and bare `id` with optional `:level`;
6. `resolve_cli_model` provider inference, slash-prefix handling, and
   per-provider fallback synthesis with the expected warning;
7. a `models.json` with a custom provider + custom models + provider-level
   override + per-model override merges correctly over built-ins (custom wins
   on `provider+id`; cost/compat/thinking deep-merge);
8. comment/trailing-comma stripping and graceful degradation: a malformed
   `models.json` yields a path-qualified error and keeps the built-in catalog;
9. validation rejects an override-only provider with no usable fields and a
   non-built-in provider with custom models but no `baseUrl`/`apiKey`;
10. routing/compat blocks survive the merge and reach the resolved model's
    request config;
11. auth resolution priority (runtime `--api-key` -> stored key -> stored OAuth
    -> env -> `models.json` key/env-name/`!command`), `authHeader` injection,
    and merged provider/model headers;
12. `AuthStatus` source labels are correct and status checks execute no
    `!command` and refresh no token;
13. OAuth provider shape: Anthropic/Copilot/Codex login/refresh/getApiKey/
    modifyModels behave against fake HTTP fixtures; Copilot `proxy-ep` base-URL
    rewrite and per-model enable are exercised; expiry refresh works under the
    lock;
14. `--thinking`/`:level` set the active level, persist, and map through the
    model's thinking-level map for a reasoning-capable adapter (and are ignored
    by `off`/unsupported models);
15. the availability gate (`getAvailable` analogue) reflects auth store +
    `models.json` keys, not just env vars;
16. ds4 resolves as a `models.json` custom provider with no special-cased
    built-in row, and the env-var shim produces an equivalent entry;
17. catalog `refresh()` picks up a `models.json` edit and a simulated
    login/logout without a process restart;
18. Chat-Completions-family product provider-construction paths use the selected
    `NativeModelSpec` and resolved request config: custom `models.json`
    providers can complete a fake provider turn, built-in custom rows preserve
    `baseUrl`/headers/routing, runtime `--api-key` reaches the provider auth
    boundary, `--thinking` reaches a reasoning-capable adapter, and direct
    `/model <ref>` goes through the shared resolver;
19. no secret/token/`Authorization`/PKCE-verifier/authorization-URL value
    appears in any archive surface produced during the run.
20. Tier 1 non-completions product construction uses the selected
    `NativeModelSpec` and resolved request config for the direct api-key +
    endpoint adapter families (`anthropic-messages`, `openai-responses`, and
    `mistral`), with fake HTTP captures proving model id, base URL,
    auth/header source, routing/compat where supported, and thinking shape where
    supported;
21. Tier 2 non-completions product construction uses the selected
    `NativeModelSpec` and resolved request config for the derived-url api-key +
    account adapter families (`google-generative-ai`, `azure-openai-responses`,
    and `cloudflare-workers-ai`), including fail-closed behavior for missing
    required endpoint/account config;
22. Tier 3 non-completions product construction uses the selected
    `NativeModelSpec` and resolved request config for the environment/SDK-shape
    adapter families (`amazon-bedrock` and `google-vertex`), including Bedrock
    thinking-body behavior; `openai-codex-responses` is explicitly covered for
    its settings-derived `RetryPolicy` threaded through the construction
    boundary;
23. `pipy run` one-shot product construction uses the same catalog-backed
    boundary as REPL product turns, including custom providers and runtime auth,
    without changing stdout/stderr output conventions;
24. startup `--native-provider`/`--native-model` resolve through the shared
    matcher, accepting custom provider names and bare refs while preserving
    documented fallback/error behavior.

Focused tests should also cover:

- `--list-models` and `--list-models <search>` output (sorted columns, fuzzy
  filter, `models.json`-error warning, no-models guidance) through the real CLI;
- `--models` scope resolution + forward/backward cycling rebinding the live
  provider/model and pinned level with no provider turn (product TUI);
- the `/model` selector over the full catalog with availability reasons,
  `:level` support, and context-clear/rebind, including a real-PTY product-path
  flow;
- initial-model priority order (`findInitialModel` analogue): CLI args, first
  scoped model when not resuming, saved default, first available default,
  first available;
- session resume restoring a `models.json` custom model and a saved thinking
  level, with the documented fallback when a restored model no longer exists or
  loses auth (`restoreModelFromSession` analogue).

An optional Pi comparison smoke (e.g.
`scripts/tmux_provider_catalog_compare.sh <out-dir>`) may compare user-visible
behavior — `--list-models` columns, `/model` selector contents, `--models`
cycling, and `provider/id:level` resolution — between pi and pipy. Exact Pi JSON
/ table byte-matching is not the hard gate; deterministic pipy conformance is.

Before treating implementation as complete, run:

```sh
uv run python scripts/parity_checks/provider_catalog_conformance.py --json
uv run pytest tests/test_native_provider_catalog*.py
uv run pytest tests/test_native_model_resolver*.py
uv run pytest tests/test_native_models_json*.py
uv run pytest tests/test_native_oauth*.py
uv run pytest tests/test_native_provider_construction*.py
uv run pytest tests/test_harness_native_cli.py -k "list_models or models or thinking"
uv run pytest tests/test_native_coding_session_terminal_pty.py -k "model"
just check
```

Update `docs/harness-spec.md` (Native Runtime Bootstrap / provider registry),
`docs/pi-parity.md` (Provider/model catalog row), `docs/parity-criterion.md`
(A-rows and the ds4 note), `README.md`, and this spec to match shipped behavior,
and get an independent review pass for the auth/OAuth and `models.json` loader
slices.
