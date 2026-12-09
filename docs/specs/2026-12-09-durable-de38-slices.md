# DE38 — durable codemode globals and model operations

**Target.** Pi durable 1.5.0, commit `f9a26365568127461c47a07a37dcb42c140a3ac5`.
**Starting point.** Pipy `41f30c72540b`. DE38 and P39 are OPEN. This specification
assigns implementation and evidence. It does not record an implementation run.
See the [DE38 work order](2026-10-19-durable-execution-plan.md#milestone-c-full-workflows-python-codemode-and-host-facilities),
[P39 gap](2026-11-30-durable-parity-gap.md), [evidence ledger](2026-10-19-durable-execution-evidence.md#parity-status)
and [DE35 handoff](2026-12-08-durable-de35-slices.md#how-de36de38-follow-on-de35).

## What Pi does at the pin

| Surface | Contract and source at the pin |
| --- | --- |
| Global declarations | In `packages/durable/src/codemode/codemode.ts`, `CodemodeToolOptions`, `CodemodeGlobal` and `CodemodeCall.execute` put discovery functions, five model functions (default on), then host globals in the start as ordered `{name, spread}` declarations. Only the host holds the executor. In `packages/codemode/src/runtime/execution.ts` (`checkGlobals`) and `prelude-source.ts` (`caller`), a name is a function or one namespace plus member. The VM rejects duplicates, built-in shadowing and function/namespace conflicts. Spread sends the positional argument list, ordinary globals send the first argument. |
| Catalog reads | `packages/durable/src/codemode/models.ts` (`CATALOG_GLOBALS`, `catalogCall`, `toModelInfo`) implements `models.getModelsOfType(type, provider?)`, `getAvailableOfType(type, provider?)` and `getModelOfType(type, provider, id)`. Types are chat, image and classifier. The available list uses configured auth, provider filtering and the abort signal. Lists preserve catalog order. Lookup requires separate provider and id strings and returns undefined on a miss. Results are detached JSON with the entire top-level headers field removed. See also `packages/ai/src/models.ts` (`getModelsOfType`, `getModelOfType`, `getAllAvailable`). |
| Snapshot and replay | Pi pins the global **declarations** at start. The catalog **answer** is a snapshot at the time of each live call. `callGlobal`, `launch`, `pump` and `onCall` in durable's `codemode.ts` journal global name, arguments and success or failure before delivery. Replay matches the call and returns its stored outcome without consulting current auth, catalog or callback. A new read after catch-up can observe a change. Ordinary exceptions reject in the guest. Host abort propagates. The counter-and-restart case in `packages/durable/test/codemode.test.ts` exercises both halves. |
| Paid calls | `asToolCall` runs before row creation and replay matching. It preserves the VM id and rewrites the two globals to `pi.codemode.models.classify` and `pi.codemode.models.generateImages` with `{model, context}` (missing arguments become null). `createModelTools` declares open parameters, unknown structured output, tools-only callers and the default unsafe replay policy. Key `c<id>` identifies the nested task. The journal refers to the child for its result. The hidden start entry retains its structured flag. Neither internal name appears in model declarations, VM tools, ALL_TOOLS, search, namespace descriptions or the prompt section's list of tools. The public model functions appear in the codemode instructions. |
| Request and result | `resolveModel` uses only provider and id to resolve the correct type against the trusted host catalog. `checkClassifierContext` and `checkImagesContext` reject invalid inputs before transport. The host passes context cancellation and telemetry to the provider. `modelResult` returns the full detached provider result, optional usage and a short text summary. Only stopReason `stop` is success. A provider-declared failure still resolves with its structured value and sets the details row to error. A validation/lookup error rejects. `packages/durable/src/harness/tool.ts` and `usage.ts` record spend under the internal tool at nested settlement. |
| Slots, rows and images | In `codemode.ts`, `callTool`, `modelSlot`, `releaseModelSlot`, `started`, `finishRow` and `details` share four slots between the paid operations **per script**. A waiter rechecks whether the script ended after acquiring a slot and before child execution. Rows use public names in issue order, with outstanding calls marked cancelled on end. Catalog/global reads have no row. `countImages` counts image blocks in structured output. In `packages/durable/src/codemode/output.ts`, `formatResult` adds the singular/plural unshown-image note before truncation when the count is positive and the script showed **no** image. Showing any image suppresses the note. |
| Oracle | `packages/durable/test/codemode-models.test.ts` drives all five functions through a faux chat and the real VM. Its seven cases cover catalog redaction, hidden nested calls and cost, structured failure, validation, eight concurrent calls, a waiter released during output spill, and generated images shown or omitted. `packages/codemode/test/sandbox.test.ts` covers spread and namespace binding. |

## What main has

Paths here are relative to `src/pipy_harness/native/` unless indicated otherwise.

- DE35a–c supply the real deterministic CPython WASI guest. `codemode/prelude.py`,
  `host.py` and `deterministic.py` share call ids, pending-call limits, framed
  delivery, acknowledgements and the fingerprint. Discovery has a fixed message
  vocabulary with dict arguments. Tools support blocking calls and
  `.submit(...).result()`. There is no general declared-global channel.
- `durable/codemode_tool.py` supplies the model-only, replay-safe parent,
  registration and section. Its options cover namespaces, budget, paths and
  limits. `codemode_docs.py` pins discovery names and a native module version.
  `codemode_journal.py` gates launches and commits before delivery. At this
  revision it refuses undecided reruns. `codemode_discovery.py` already hides
  entries under `pi_codemode__` and keeps them in the private start record.
- `catalog.py` and `catalog_state.py` provide ordered chat rows, configured
  models, auth availability and overlays. `NativeModelSpec` can hold headers,
  base URL and provider compatibility data. `providers/openrouter.py` serves
  chat. Neither image input support on a chat row nor its API key implements an
  image-generation or classifier operation. `durable/tool_conversations.py`'s
  `DurableToolApi` has no typed models service.
- `durable/tool_nested.py` provides keyed admit/reattach and distinguishes
  cancelling a wait from ending an owned child. `tool_execution.py` and
  `tool_recovery.py` handle receipts and unsafe interruptions. `generation.py`
  initializes `pi.usage.tools`, but `tools/base.py:ToolExecutionResult` lacks
  execution spend. There is no paid-child charge on this path yet.
- `src/pipy_harness/durable_host_agent.py` already passes configured MCP
  exposure to `durable/tool_adapters.py`: explicit codemode is tools-only.
  The port-only fallback loses the distinction from deferred. The host installs
  tool search for deferred tools, and does not install durable codemode.
  [DE34d decisions 23–26](2026-12-08-durable-de34-slices.md#de34d-decisions-2026-12-08)
  explain the distinction.

## Slices, order and dependencies

The DE36 and DE37 slice documents are absent from this main revision.
DE36 owns matching, catch-up, keyed reattachment and child cleanup. DE37
owns successful store/result atomicity, structured result mapping, details,
image output and stable spill paths. Use their integrated interfaces when
available. The following units subdivide DE35's a/b/c outline. Each row
is one worker assignment and starts OPEN.

| Slice | Deliverable | Requires |
| --- | --- | --- |
| DE38a1 | Generic host globals from declaration to Python guest, journal and replay | DE35, DE36 replay, DE37 (module version base) |
| DE38a2 | Typed model catalog, public projection and three read globals | a1 |
| DE38b1 | Classifier and image operations through a typed host port, validation and injected provider | a2 |
| DE38b2 | Native classifier transport and typed rows for capable OpenRouter models | b1 |
| DE38b3 | Native image-generation transport and typed rows for capable OpenRouter models | b1 |
| DE38b4 | Execution usage in the nested receipt and conversation ledger | DE24/25 keyed settlement, b1 result contract |
| DE38b5 | Route the two paid globals to hidden children, with shared admission, concurrent owned-child dispatch and cancellation | a1, b1, b4, DE36, DE37 result mapping |
| DE38b6 | Recovery cuts, call details and generated-image note through the real guest | b5, DE37 atomic result and output |
| DE38c1 | Durable host installation, MCP exposure and product options | a2, b2, b3, b6, DE34d |
| DE38c2 | Pinned comparison, capability documentation and P39 evidence | all above, integrated DE37 |

Land a1 then a2. b2, b3 and b4 can proceed independently from b1 with
operation-specific transport files. b5/b6 can exercise injected providers
while the transports land. Activate the product surface in c1 only when
both operation families and the recovery path are available.

## Design decisions and declared differences

1. **Ship generic globals with DE38.** Add a host declaration with name,
   spread flag and executor(args, invocation API, cancellation context).
   Store only name and argument convention. Expose a blocking Python
   callable and a submit form sharing the tool id sequence. Preserve DE34
   keyword-dict discovery. For new globals use Pi's first positional
   argument or ordered spread list. Store a new global's arguments as its
   positional list, so an omitted argument (`[]`) differs from JSON null
   (`[null]`) in storage; a missing `args` field stays reserved for
   arguments that cannot be journaled (DE35 decision 29), so replay tells
   all three apart. Map omitted and null to Python `None` on delivery and
   give the host executor an absence sentinel.
   Reserve guest bindings, Python keywords, private names and the built-in
   models namespace. Validate collisions before starting the guest.
   A callback can run again if killed before its journal commit. Hosts put
   irreversible work behind a keyed, unsafe nested tool. The invocation API
   gives the executor the durable guest call id and admits at most one
   keyed nested child per global call, under the fixed key `g<id>` that
   the executor cannot choose (further work runs inside that child). Two
   identical calls get distinct children, and re-running an unfinished
   call reattaches its original child even when earlier calls are served
   from the journal. A replacement executor that asks for another tool or
   other arguments at that key gets the existing nested key mismatch
   (`NestedCallRefused`) and admits nothing. Before an
   executor runs, its call's name and arguments are committed as a journal
   intent; a rerun compares that intent (DE36 divergence) before it runs
   the callback again, so a divergent replay cannot enter another callback
   and admit children under the old call id.
2. **Pin each answer where Pi does.** Resolve live calls against the
   current model service. Never refresh the entire catalog in the start
   transaction or while replaying a journaled call. Use exact provider/id
   matching for these operations, even though CLI catalog lookup folds case.
   Bump the native codemode module version relative to the integrated DE37
   version whenever the observable run protocol changes. A previously decided
   result returns unchanged. An older undecided start gets the existing
   version-refusal outcome before any callback, spend or new child.
3. **Project at the host boundary.** Use an explicit public row serializer
   for each type (identity, name, API, input/output modalities, public costs
   and limits, public model capabilities). Omit transport URL, headers,
   arbitrary compatibility/credential objects and auth resolver state.
   Pi preserves an ordinary baseUrl and other serializable non-header
   metadata. The narrower projection also covers credentials in custom URLs.
   Available means configured auth plus the provider's availability filter.
   Credential checks and private model lookup stay in the host.
4. **Use a native typed port for actual operations.** Extend the merged
   host catalog with explicit image and classifier rows. Bind the service
   through the durable invocation and allow injection for offline tests.
   Deliver both operations for the existing OpenRouter provider using the
   pinned `packages/ai/src/providers/openrouter.ts` routes,
   `api/typesafe-system-one.ts`, `api/system-one-shared.ts` and
   `api/openrouter-images.ts` (all under `packages/ai/src/` for the
   API files). Other providers expose only implemented capabilities.
   This satisfies the plan's provider boundary with the existing HTTP/auth
   stack. Both paid transports refuse HTTP redirects (the shared urllib
   opener in `http.py` follows them and would forward Authorization and
   custom headers to another origin); a redirect is a provider error. No dependency or general-purpose classifier, CLI or image product
   is needed.
5. **Keep the script API Pythonic and the records recognizable.** Use
   `models.get_models_of_type`, `get_available_of_type`, `get_model_of_type`,
   `classify` and `generate_images`. Keep Pi JSON keys such as
   `stopReason`, `mimeType` and `errorMessage`. Register the two paid
   children as `pi_codemode__models_classify` and
   `pi_codemode__models_generate_images` with stable implementation and
   revision identities. This follows DE34 decision 16 on legal tool names.
   Use the Python public name for the details row and the native internal
   name for spend. Bind only declared globals, and only visible tools on
   the guest wire. Verify the internal registrations belong to codemode.
6. **Preserve paid-call identity before DE36 compares it.** Translate
   the public global into a tool with the same id, keyed `c<id>`. Resolve
   execution solely by typed provider/id from the host, ignoring guest
   attempts to supply a URL, headers, API or credentials. For valid model
   references retain only provider/id in the nested model argument and
   bounded row preview. The full context remains the private task input.
   Pi compares the complete guest model object in nested arguments. Native
   compares the effective model identity and complete context, so ignored
   model metadata cannot become transport authority or leak into a receipt.
7. **Admit four paid children per parent script.** Share slots across
   classify and generate_images, also when reattaching. Keep ordinary tools
   and journaled reads out of this pool. Admit in waiting order on the
   parent dispatcher. Check the replay gate, committed issued count and
   terminal/cancel state at the actual handoff to nested execution. Bind a
   queued worker handoff to the same end/cancel guard. Because
   `DurableNestedCalls.execute` queues `_call` and the admission transaction
   runs later without the script's signal, the script-end check belongs in
   that admission transaction: script termination and child admission are
   serialized on one guard, so a script that ended before admission commits
   creates no child and sends no request. Release capacity on
   every completion or failure, and wake or cancel waiters on end. The
   16-pending-request guest protocol limit serves a separate purpose.
   At this revision the scheduler's `_drive_owned` runs one owned child
   at a time, so four admitted children would still make one provider
   call. b5 owns that change: owned children of one invocation are
   dispatched concurrently, keeping `_drive_owned`'s end/seal checks and
   failure boundary for each child.
8. **Settle spend once under the child's durable identity.** Persist
   optional typed provider usage in the winning receipt. Add it under the
   internal name in the same transaction that publishes the nested result,
   including a provider-declared error with usage. Use existing receipt
   and settlement ownership, with no second accounting by the parent,
   replay, hook observer or guest. An uncertain interruption has no invented
   cost. An old receipt lacking usage remains readable.
9. **Ship the extension as a unit.** Enabling durable codemode enables its
   model functions by default. A host `models=False` option omits the five
   declarations, both children and model instructions while retaining
   discovery and generic globals. The explicit product selection and MCP
   auto-enable policy use the same factory. Tools-disabled sessions skip
   installation. Preserve explicit MCP exposure at publication, including
   the port-only path. Codemode-only tools remain inaccessible to model
   calls and tool search. Keep workspace name precedence and report a
   collision with the parent, extension or internal names before installing
   any part of the built-in extension.

## Acceptance and evidence per slice

These are future implementation checks. Exercise storage-backed behavior on
Memory and SQLite. Use fresh processes and an independently observed effect
counter for SQLite crash cuts, with a blocking rendezvous at each cut as in
`tests/durable/test_initial_submission_identity.py`. Record test IDs and
observations with the delivered revision.

| Slice | Acceptance evidence |
| --- | --- |
| **a1** | Port Pi's `next` counter case with the real guest. Before restart the first call returns 1. Change the callback, then verify replay makes zero callback calls and a new call after catch-up executes the replacement. Cover absent vs null, scalars and spread lists, two identical calls with distinct keyed children, a cut inside an unfinished callback whose rerun reattaches its own child, a replacement executor asking for another child at that key refused, a changed name/args at that intent refused before the callback runs, omitted vs null vs unjournalable arguments told apart on replay, dotted names, declaration collisions, callback errors, cancellation, removed live executor and undeclared wire names. Interleave a tool, discovery and custom global. Check id/order, journal before delivery, and divergence before any new effect for changed historical name/args. Include old-version refusal and stored-outcome reuse. |
| **a2** | Through the guest, exercise all three reads for chat, classifier and image, with/without provider, filtered auth, exact-case misses, empty list, missing id and invalid type/argument shapes. Check stable order, detached values and cancellable availability. Cut after answer commit before delivery, change catalog/auth, and observe the old answer on replay and a fresh answer on a later read. Plant distinct synthetic markers in configured headers (including non-Authorization headers), credential state and URL. Assert absence from guest values, persisted start/journal/child inputs, script output, errors, inspection and fixture artifacts. Inspect logical records while task docs are live. |
| **b1** | Use a fake with independent classifier/image counters. Validate classifier state object, optional image blocks and non-empty questions. Cover choice (non-empty label/string mapping), score (non-empty string levels) and bool (true/false meanings), per-question instructions and bad nested paths. Image input requires a non-empty list of text/image blocks. Match Pi's acceptance of an image-only input. Invalid shapes, unknown/wrong model type and unavailable operation give actionable errors with zero transport calls. Resolve a forged model's URL/headers/API against trusted settings. Check full answers/output, timestamps, stop reason, optional error/usage, including non-stop results that carry a value. |
| **b2** | Through the native classifier port, capture outgoing requests at an injected HTTP transport for the registered System One row. Compare choice/score/bool wire shapes (including public bool to wire noul), optional image input, parsed answers/usage and provider errors with the pinned adapter. Exercise cancellation and absent auth with no credential in outcomes. A chat-only provider remains explicitly unsupported. |
| **b3** | Through the native image port verify mixed text/image input, trusted endpoint, parsed output order, MIME/base64, provider error and optional usage against a fake HTTP server or transport. Separate image-generating rows from chat rows accepting images. A cross-origin redirect (for b2 too) is refused and the redirect target receives no request carrying provider credentials. Exercise unsupported provider, cancellation, malformed provider payload and configured auth. Prove one invocation cannot be silently retried by a generic chat retry path. Apply the same no-duplicate-dispatch check to b2. |
| **b4** | Settle two different child keys under one tool name. Observe the sum, each receipt once, fractional costs and token/cache fields, absent vs zero usage, a failed call with reported usage and no charge to the parent or chat ledger. Exercise concurrent settlement, recovery after receipt before publication, and repeated reopen after publication. The nested result and the ledger increment appear together or neither appears. Verify the no-usage receipt from before this change. |
| **b5** | Run eight mixed paid calls from one real guest using submit. Gate the fake provider on events, observe four simultaneously and eight total, and release out of issue order. Exercise exception release, independent scripts, and a catalog read and an ordinary tool while all four slots are occupied. Inspect live/keyed tasks, issued counts and public issue-order rows. Port Pi's six calls followed by a journaled read and a slow spill. Release the first four while formatting: exactly four starts, zero late child admissions, two waiting rows cancelled. End the script after a worker passes the handoff guard but before its admission commit: no child, no request. Repeat for explicit abort, timeout and divergence; propagate cancellation to running children and drain all owned work. |
| **b6** | SIGKILL before the issued-count gate (zero prior effects), after an unsafe child's intent/provider acceptance before receipt (one observed request, committed interrupted/uncertain result, no redispatch), after winning child receipt before parent delivery, and after parent result/store commit. Repeat resume: one child/key, unchanged spend, reused outcome and no provider send. A historical key/name/context mismatch admits no fresh effects. Check structured non-stop results resolve yet give error rows; validation failures reject. Compare generated zero/one/many, none shown, one of many shown, an unrelated shown image and replay: exact note/count once, stable DE37 image blocks/paths and truncation. |
| **c1** | Test explicit selection without MCP, MCP codemode-only auto-enable, auto-enable off, mixed direct/deferred/hidden, optional WASI runtime missing, name collisions, models off and tools disabled. Run a script through headless and RPC, then reopen SQLite. Assert hidden names absent from the model's actual declaration, tools namespace, ALL_TOOLS, tool search, describe and prompt listings. The public instructions track the option. A disabled or missing runtime cannot trigger a provider call. An incompatible saved catalog follows the existing compatibility refusal. |
| **c2** | Add a pinned `codemode-models-v1` comparison using [the reference workflow](../durable-reference.md). Drive equivalent real scripts against deterministic providers, preserving the seven upstream cases and the generic-global restart trace. Compare ordered public results/details, stopped waiters, provider counts/high-water mark, image presence/note, structured errors, redaction and per-child spend. Include a negative control for an extra fifth start, leaked header or double charge. Derive expected observations from Pi. Hash manifests and record declared field/name differences individually. Run the native crash matrix separately, and a live capability probe for each implemented operation if configured auth is available. Report probed operation/status or reason skipped without credential values. |

At delivery update [codemode](../codemode.md), [durable tools](../durable-tools.md),
[provider capabilities](../provider-catalog.md), release notes and the plan/evidence
rows with fixture provenance, backend/reopen cuts, counts and review verdict.
The comparison projects Python spelling, absent-to-None delivery, the narrower
public catalog, effective nested model arguments, internal names, native
providers and the DE35/37 guest/output differences. It must still detect
different outcomes, spend, visibility and admission. Close P39 only on the
integrated implementation with this evidence. DE39 and DE45 consume that receipt.
