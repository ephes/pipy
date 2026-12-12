# DE38 — durable codemode globals and model operations

**Target.** Pi durable 1.5.0, commit `f9a26365568127461c47a07a37dcb42c140a3ac5`.
**Starting point.** Pipy `41f30c72540b`. DE38 is closed with DE38c2
([decisions](#de38c2-decisions-2026-12-12)); P39 passes and closes with the
integrated gates. This specification
assigns implementation and evidence. DE38a1 is done
([decisions](#de38a1-decisions-2026-12-11)), DE38a2 is done
([decisions](#de38a2-decisions-2026-12-11)), DE38b1 is done on its branch
([decisions](#de38b1-decisions-2026-12-11)), DE38b2 is done on its branch
([decisions](#de38b2-decisions-2026-12-11)), DE38b3 is done on its branch
([decisions](#de38b3-decisions-2026-12-11)), DE38b4 is done on its branch
([decisions](#de38b4-decisions-2026-12-11)), DE38b5 is done on its branch
([decisions](#de38b5-decisions-2026-12-11)), DE38b6 is done on its branch
([decisions](#de38b6-decisions-2026-12-11)), DE38c1 is done on its branch
([decisions](#de38c1-decisions-2026-12-11)), DE38c2 is done on its branch
([decisions](#de38c2-decisions-2026-12-12)).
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

The DE36 and DE37 slice documents were absent from the revision this
specification was written at; they are on main now
([DE36](2026-12-08-durable-de36-slices.md),
[DE37](2026-12-08-durable-de37-slices.md)) and DE38a1 builds on their
integrated interfaces. DE36 owns matching, catch-up, keyed reattachment
and child cleanup. DE37 owns successful store/result atomicity, structured
result mapping, details, image output and stable spill paths. The
following units subdivide DE35's a/b/c outline. Each row is one worker
assignment and starts OPEN.

| Slice | Deliverable | Requires | Status |
| --- | --- | --- | --- |
| DE38a1 | Generic host globals from declaration to Python guest, journal and replay | DE35, DE36 replay, DE37 (module version base) | Done (branch `durable-de38a1-1211`) |
| DE38a2 | Typed model catalog, public projection and three read globals | a1 | Done (branch `durable-de38a2-1211`) |
| DE38b1 | Classifier and image operations through a typed host port, validation and injected provider | a2 | Done (branch `durable-de38b1-1211`) |
| DE38b2 | Native classifier transport and typed rows for capable OpenRouter models | b1 | Done (branch `durable-de38b2-1211`) |
| DE38b3 | Native image-generation transport and typed rows for capable OpenRouter models | b1 | Done (branch `durable-de38b3-1211`) |
| DE38b4 | Execution usage in the nested receipt and conversation ledger | DE24/25 keyed settlement, b1 result contract | Done (branch `durable-de38b4-1211`) |
| DE38b5 | Route the two paid globals to hidden children, with shared admission, concurrent owned-child dispatch and cancellation | a1, b1, b4, DE36, DE37 result mapping | Done (branch `durable-de38b5-1211`) |
| DE38b6 | Recovery cuts, call details and generated-image note through the real guest | b5, DE37 atomic result and output | Done (branch `durable-de38b6-1211`) |
| DE38c1 | Durable host installation, MCP exposure and product options | a2, b2, b3, b6, DE34d | Done (branch `durable-de38c1-1211`) |
| DE38c2 | Pinned comparison, capability documentation and P39 evidence | all above, integrated DE37 | Done (branch `durable-de38c2-1212`) |

Land a1 then a2. b2, b3 and b4 can proceed independently from b1 with
operation-specific transport files. b5/b6 can exercise injected providers
while the transports land. Activate the product surface in c1 only when
both operation families and the recovery path are available.

## Design decisions and declared differences

1. **Ship generic globals with DE38.** Add a host declaration with name,
   spread flag and executor(args, cancellation context).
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
   A callback can run again if killed before its journal commit, as in
   Pi, so a generic executor gets no nested-call or other durable-effect
   API: it is a journaled read or an idempotent host action. Irreversible
   host work is a tool (visible, or hidden like the two paid model
   operations), which already has the `c<id>` key, DE36 matching and
   unsafe-interruption handling. Decision (round 4 review, simplified
   design): giving executors keyed children needed an intent record, a
   fixed key and a fatal mismatch path of its own; routing effects through
   the existing tool path needs none of them.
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
| **a1** | Port Pi's `next` counter case with the real guest. Before restart the first call returns 1. Change the callback, then verify replay makes zero callback calls and a new call after catch-up executes the replacement. Cover absent vs null, scalars and spread lists, a cut inside a callback before its journal commit (the callback runs again, the guest sees one answer), omitted vs null vs unjournalable arguments told apart on replay, dotted names, declaration collisions, callback errors, cancellation, removed live executor and undeclared wire names. Interleave a tool, discovery and custom global. Check id/order, journal before delivery, and divergence before any new effect for changed historical name/args. Include old-version refusal and stored-outcome reuse. |
| **a2** | Through the guest, exercise all three reads for chat, classifier and image, with/without provider, filtered auth, exact-case misses, empty list, missing id and invalid type/argument shapes. Check stable order, detached values and cancellable availability. Cut after answer commit before delivery, change catalog/auth, and observe the old answer on replay and a fresh answer on a later read. Plant distinct synthetic markers in configured headers (including non-Authorization headers), credential state and URL. Assert absence from guest values, persisted start/journal/child inputs, script output, errors, inspection and fixture artifacts. Inspect logical records while task docs are live. |
| **b1** | Use a fake with independent classifier/image counters. Validate classifier state object, optional image blocks and non-empty questions. Cover choice (non-empty label/string mapping), score (non-empty string levels) and bool (true/false meanings), per-question instructions and bad nested paths. Image input requires a non-empty list of text/image blocks. Match Pi's acceptance of an image-only input. Invalid shapes, unknown/wrong model type and unavailable operation give actionable errors with zero transport calls. Resolve a forged model's URL/headers/API against trusted settings. Check full answers/output, timestamps, stop reason, optional error/usage, including non-stop results that carry a value. |
| **b2** | Through the native classifier port, capture outgoing requests at an injected HTTP transport for the registered System One row. Compare choice/score/bool wire shapes (including public bool to wire noul), optional image input, parsed answers/usage and provider errors with the pinned adapter. Exercise cancellation and absent auth with no credential in outcomes. A chat-only provider remains explicitly unsupported. |
| **b3** | Through the native image port verify mixed text/image input, trusted endpoint, parsed output order, MIME/base64, provider error and optional usage against a fake HTTP server or transport. Separate image-generating rows from chat rows accepting images. A cross-origin redirect (for b2 too) is refused and the redirect target receives no request carrying provider credentials. Exercise unsupported provider, cancellation, malformed provider payload and configured auth. Prove one invocation cannot be silently retried by a generic chat retry path. Apply the same no-duplicate-dispatch check to b2. |
| **b4** | Settle two different child keys under one tool name. Observe the sum, each receipt once, fractional costs and token/cache fields, absent vs zero usage, a failed call with reported usage and no charge to the parent or chat ledger. Exercise concurrent settlement (owned children settle one at a time until b5, so b4 checks sibling calls issued from two threads and b5 the overlapping settlements), recovery after receipt before publication, and repeated reopen after publication. The nested result and the ledger increment appear together or neither appears. Verify the no-usage receipt from before this change. |
| **b5** | Run eight mixed paid calls from one real guest using submit. Gate the fake provider on events, observe four simultaneously and eight total, and release out of issue order. Exercise exception release, independent scripts, and a catalog read and an ordinary tool while all four slots are occupied. Inspect live/keyed tasks, issued counts and public issue-order rows. Port Pi's six calls followed by a journaled read and a slow spill. Release the first four while formatting: exactly four starts, zero late child admissions, two waiting rows cancelled. End the script after a worker passes the handoff guard but before its admission commit: no child, no request. Repeat for explicit abort, timeout and divergence; propagate cancellation to running children and drain all owned work. With owned children dispatched concurrently, settle overlapping paid children and check each charge once and the sum (moved from b4). |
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

## DE38a1 decisions (2026-12-11)

DE38a1 delivers decision 1 and the module-version part of decision 2:
`codemode/host_globals.py` (declaration, checks, executor contract), the
guest's bindings and `global` wire message (`codemode/prelude.py`,
`codemode/host.py`, `codemode/deterministic.py`), the start pin and the
journal (`durable/codemode_docs.py`, `durable/codemode_journal.py`) and
`CodemodeToolOptions.globals` (`durable/codemode_tool.py`). No model
global, catalog or paid operation is declared yet (a2, b*). Decisions the
worker took:

1. **The executor contract.** `CodemodeGlobal(name, execute, spread=False)`;
   `execute(args, call)` is a blocking host function that returns a JSON
   value (`None` included) and runs on a thread of its own, like every
   blocking wait of the attempt. `args` is a spread global's positional
   list, else the first argument or `NO_ARGUMENT`. `call` is a
   `GlobalCall` whose only field is `cancel`, the attempt's stop event:
   it is set when the script ended, the host stopped the call or the
   attempt diverged, so a waiting executor can return. The attempt's end
   waits for its running executors, as it waits for its nested waits, so
   an executor must honour `cancel`. The executor's thread checks the stop
   and the host's cancellation right before it starts the executor, under
   a lock the attempt also sets its stop under, so a call queued before
   the attempt stopped starts nothing and an executor starts before the
   stop or never; one let start before it runs to its end and its answer
   is dropped, the boundary a nested call admitted before the end has
   (DE36 decision 4; review rounds 1 and 2). "Let start" is the admission
   under that lock: the executor is called right after the lock is
   released, so a stop landing in between finds an admitted executor that
   may start with `cancel` already set and must return. Review round 3
   asked to close that gap; holding the lock across the executor call
   would make the stop wait for the executor, and the gap does not change
   anything an executor observes beyond "cancel set when it starts", so the
   finding was declined.
   `DurableCodemodeTool` takes the options' globals once, checks and keeps
   that tuple: a later change to a mutable sequence is neither checked late
   nor pinned (review round 1).
2. **Outcomes.** A value is detached (`OwnedJson`) and journaled as
   `{"ok": true, "value"}`; an exception's text, or `<name>() failed`
   when it has none or its text cannot be formatted (review round 2; a
   `str` subclass from `__str__` is copied to a plain `str` before any of
   its methods run, review round 3), as
   `{"ok": false, "message"}`; any `BaseException`
   counts, a cancellation the executor raises itself included, which would
   otherwise end the attempt's task without a reply (review round 1), which raises
   `ValueError` in the guest, as a discovery helper's error does (Pi
   rejects with an `Error`). A value that is not durable JSON (NaN, an
   integer beyond 2^53) is the script's error too: storing it would fail
   the journal commit and with it the whole call. An executor that ends
   after the attempt stopped, with a value or an exception, answers
   nothing and leaves no entry (Pi: a host abort propagates, a result after
   the end has nowhere to go); a later attempt runs it again.
3. **The guest binding.** Positional arguments only (keywords raise
   `TypeError` before anything is sent); a plain global sends only its
   first argument, as Pi's `args[0]` does, extra ones are dropped.
   `name.submit(...)` returns the same `PendingCall` as a tool's
   `.submit`, and `.result()` raises the same `ValueError` again. A
   namespace is a `GlobalNamespace`: members as attributes in declaration
   order, nothing can be set or deleted, and reading a missing member
   raises `AttributeError` with Pi's guard text (members equal but for
   case and punctuation, else containing or contained, else up to 20
   listed); unlike the `tools` message no `difflib` fallback, as Pi.
4. **The wire.** A declared global's call is its own guest message,
   `{"type": "global", "id", "name", "args": [...]}`, with the tool
   calls' id sequence and a discovery helper's reply; the run request
   lists `globals` (`{name, spread}`) only when there are any. A
   `global` line naming a global the run did not declare, or whose `args`
   is not a list, and a `discover` line naming a declared global, are
   protocol violations (sandbox error); the ordinary (non-durable) host
   refuses every `global` line.
5. **Names.** `check_globals` refuses, before any worker starts (in
   `DurableCodemodeTool`, `codemode_extension` and `start_script`), names
   that are not one ASCII identifier or one namespace plus member, Python
   keywords, names starting with `_`, the prelude's bindings
   (`prelude.GUEST_BINDINGS`) and `models` as a function or namespace,
   duplicates and a function that is also a namespace. Python built-ins
   are **not** reserved: Pi's counter global is `next`, and a declared
   global shadows a built-in only in the script's namespace, as the
   script's own assignment would (Pi's JavaScript built-ins are frozen,
   so its VM cannot shadow them: a declared difference).
6. **The start and the journal.** `start.globals` keeps each discovery
   helper's `{name}` (DE35 decision 25) and appends each declared
   global's `{name, spread}`; the run binds exactly those, whatever the
   host declares now. A journal entry's `global.args` is the positional
   list (`[]`, `[null]`, ...) and is left out when the arguments are not
   durable JSON (DE35 decision 29), so replay tells the three apart with
   the existing equality (DE36 decision 5); a list never equals a
   discovery helper's object. A live call of a global the start declared
   but the host no longer has answers `Unknown global <name>`, as Pi's.
   `describe` spells a declared global's call `name(<JSON>, <JSON>)`.
7. **Version and fingerprint.** `CODEMODE_MODULE_VERSION` is 3: the start,
   the guest protocol and the journal changed, so an undecided start of
   version 2 gets the existing refusal before any executor, spend or
   child. The prelude changed, so the fingerprint did: the
   `codemode-journal-v1` and `codemode-replay-v1` fixtures are rewritten
   and their `globals-keyword-arguments` and `module-version` differences
   restated.

### Pi's cases and the native tests

| Pi case | Native test |
| --- | --- |
| `codemode.test.ts` journals globals with their results and hands a replay the recorded ones | `test_a_replay_answers_a_journaled_global_and_a_new_call_runs_the_new_executor` (Memory, SQLite), `test_a_sigkill_between_a_globals_journal_commit_and_delivery_replays_it` (reopened SQLite) |
| `codemode.test.ts` ends the call when a resumed script calls a global with other arguments | `test_a_changed_historical_name_or_arguments_diverge_before_any_effect` (five edits) |
| `codemode.test.ts` keeps a global's undefined result undefined, live and replayed | `test_absent_null_unjournalable_and_failed_calls_replay_as_they_ran` (`None`) |
| `codemode.test.ts` drops a global's result that arrives after the script finished | `test_a_globals_result_after_the_script_ended_is_dropped` |
| `codemode.test.ts` ends the call when a rerun makes a global call where an earlier attempt made a tool call | DE36c's discovery-global port (the check does not depend on the global's kind) |
| `sandbox.test.ts` exposes globals as top-level functions without recording them as calls | `test_globals_share_the_id_sequence_with_tools_and_discovery` |
| `sandbox.test.ts` groups namespaced globals and spreads arguments on request | `test_spread_sends_the_positional_list_and_plain_sends_the_first` |
| `sandbox.test.ts` names the members of a namespace when a script reads one that does not exist | `test_a_namespace_names_its_members_and_cannot_be_changed` |
| `sandbox.test.ts` rejects invalid and reserved global names | `test_invalid_and_reserved_names_are_refused`, `test_duplicates_and_namespace_conflicts_are_refused` |

The guest tests are in `tests/test_native_codemode_host_globals.py`, the
durable ones in `tests/durable/test_durable_codemode_globals.py` (Memory
and SQLite through an in-process rerun; SQLite reopened after a SIGKILL
between a global's journal commit and its delivery and after a SIGKILL
inside the executor). DE38a1 adds no Pi comparison phase; c2 owns the
pinned `codemode-models-v1` comparison and its generic-global restart
trace.

Limits: the executor gets no durable API by design (decision 1); an
executor that ignores `cancel` holds the attempt's end until it returns.

## DE38a2 decisions (2026-12-11)

DE38a2 delivers decision 3 and the catalog half of decisions 2, 4 and 5:
the typed catalog and its projection (`catalog_types.py`), the three
reads (`durable/codemode_models.py`), the built-in `models` names
(`codemode/host_globals.py`, `MODEL_GLOBALS`) and
`CodemodeToolOptions.models` (`durable/codemode_tool.py`). Decisions the
worker took:

1. **The catalog is injected through the tool's options.** Pi reads
   `api.models` from the Harness; pipy's `DurableToolApi` has no model
   service, and host installation is c1's. `CodemodeToolOptions.models`
   takes a `ModelCatalogPort` (`TypedModelCatalog(catalog_state)` in a
   host, a fake offline); without one the tool declares no `models`
   namespace. c1 binds the host's `ProviderCatalogState` by default and
   adds the `models=False` option (decision 9).
2. **The reads are generic declared globals.** The three
   `CodemodeGlobal`s (spread, Pi's order, after the discovery helpers and
   before the host's globals) run DE38a1's path unchanged: start pin,
   executor thread, journal before delivery, replay without a catalog
   read, divergence on a changed name or argument. `check_globals(...,
   builtin=True)` admits exactly `MODEL_GLOBALS` in a run's pinned
   declarations (`start_script`); a host's `globals` never may use
   `models`. b5 adds the two paid names to that tuple.
3. **No module version bump.** Neither the guest protocol, the prelude
   (the `models` namespace is the generic `GlobalNamespace`) nor the start
   format changed: a start without a catalog is the DE38a1 start, and one
   with the three declarations exists only from this code, so an undecided
   version-3 start reruns as it was pinned. The two codemode fixtures are
   unchanged but for their closure pins.
4. **Typed rows.** Image and classifier rows are their own dataclasses
   (`NativeImageModelSpec` with `output`, `NativeClassifierModelSpec` with
   `context_window` and `compat`), held next to the merged chat catalog;
   the built-in tables are empty until b2/b3. `models.json` has no `type`
   field, so a custom image or classifier row cannot be configured yet.
5. **The projection.** One explicit serializer per type in Pi's keys:
   `id`, `name`, `api`, `provider`, `type`, `input`, `cost` (`tiers` when
   set), then chat `reasoning`, `thinkingLevelMap` (when set),
   `contextWindow`, `maxTokens`; image `output`; classifier
   `contextWindow`. `type` is always present (Pi's chat rows usually leave
   it out; a declared difference for c2). Pi's `baseUrl` and any
   `compat` are left out (decision 3); `inputLimits`, `promptCache` and the
   sampling defaults do not exist on pipy rows.
6. **Availability.** A read checks each provider's configured auth once,
   in catalog order (`ProviderCatalogState.provider_configured`: a runtime
   `--api-key` counts only for the provider it belongs to, as Pi's
   runtime key; the CLI's `provider_available` keeps counting it for
   every provider, review round 1), then applies the account filter to
   the chat rows (`filter_account_models`: Copilot's list) without a
   second auth check (review round 1); a non-chat row of an
   authenticated provider is available, as Pi's `getAllAvailable` without
   `filterAllModels`. The call's `cancel` is checked before each
   provider's check and after the account filter, before answering
   (review round 2), so a read ends once the script
   or host stops the call; a provider check already running is local and
   synchronous and is not interrupted (Pi races its auth promise against
   the abort signal).
7. **Error texts.** Pi's messages in Python spelling: an unknown type
   shows a string as JSON and anything else described (`None`, `an int`,
   `a list`, `{ id, provider }`); the lookup's hint names
   `models.get_model_of_type("classifier", "typesafe", "jev-latest")`.
   Pi's `undefined` and `null` are both `None`.
8. **Threads.** The executor reads the catalog state on its own thread.
   These are reads (rows, provider auth, the Copilot filter); the auth
   store and the `models.json` catalog replace whole mappings when they
   reload, so a read sees the state before or after a refresh. c1 binds
   the live host state and keeps its refreshes where they are.
9. **Instructions.** Pi's `MODELS_DESCRIPTION` describes all five
   functions together, so the codemode section does not list the reads
   yet; c1 adds it when it installs the unit ("the public instructions
   track the option").

### Pi's cases and the native tests

| Pi case | Native test |
| --- | --- |
| `codemode-models.test.ts` reads the model catalog without credentials in headers | `test_a_script_reads_the_typed_catalog_through_the_tool` (Memory, SQLite: all three reads per type, provider filter, auth filter, exact-case misses, empty list, missing id, invalid shapes, detached values, submit, a row in a tool's input; planted header, URL, key and stored-credential markers absent from answers, start, journal, nested inputs, output, inspection and the SQLite files) |
| `codemode.test.ts` journals globals with their results and hands a replay the recorded ones (the snapshot half) | `test_a_replay_answers_the_journaled_snapshot_and_a_later_read_is_fresh` (Memory, SQLite: cut between the answer's journal commit and its delivery, catalog and auth changed, old answer replayed without a read, fresh answer after the catch-up), `test_a_sigkill_after_the_answers_journal_commit_replays_the_old_snapshot` (reopened SQLite, task documents inspected while live) |
| `models.ts` `getAvailableOfType` with the abort signal | `test_an_availability_read_ends_with_the_script` (Memory, SQLite: the attempt cut inside the first provider's auth check), `test_an_availability_read_stops_when_cancelled` |
| `models.ts` `getAvailableOfType` with configured auth | `test_a_runtime_api_key_makes_only_its_own_provider_available`, `test_one_auth_check_per_provider_on_the_real_state`, `test_the_typed_catalog_reads_the_merged_catalog_and_auth` |

The unit cases (types, order, exact matching, availability, projection,
error texts, the `models` reservation) are in
`tests/test_native_catalog_types.py`. c2 owns the pinned comparison.

Review: Codex `gpt-6.2-sol` high. Round 1 (ISSUES): the runtime key
counted for every provider (Critical, fixed with a regression test), auth
checked again per chat row, a vacuous cancellation test, no guest
classifier availability, stale fixture difference texts (all fixed).
Round 2 (ISSUES, one Warning): no cancel check after the account filter;
fixed with a unit case and no further round, since an answer after the
attempt's stop is dropped anyway (DE38a1 decision 2).

Limits: no built-in image or classifier row (b2/b3) and no `models.json`
way to add one; the codemode section does not describe `models` yet (c1);
a provider auth check already running is not interrupted by a cancel.

## DE38b1 decisions (2026-12-11)

DE38b1 delivers the request and result half of decisions 4 and 6 below
the hidden children: the port (`model_operations.py`, Pi pi-ai
`Models.classify`/`generateImages` with `utils/model-operations.ts`) and
what each child runs (`durable/codemode_model_calls.py`, Pi durable
`codemode/models.ts` `resolveModel`, `checkClassifierContext`,
`checkImagesContext`, `modelResult` and the two `execute` bodies). No
transport (b2/b3), no child, admission or routing (b5), no settlement
(b4). Decisions the worker took:

1. **Two modules, one injected port.** `ModelOperations(provider_configured,
   classifiers, images, clock)` keys each operation's implementation by
   provider name (Pi `Provider.classify`/`generateImages`); a provider
   serving several APIs dispatches on `model.api` itself. b2/b3 register
   the OpenRouter transports there, tests inject fakes, b5 binds the port
   through the durable invocation and c1 builds it from the host's
   catalog state. `classify_call`/`generate_images_call` take the
   script's `model` and `context` (b5 maps Pi's `{model, context}` tool
   arguments, missing ones as `None`), the typed catalog, the port and
   `ModelCallOptions(cancel, telemetry)`.
2. **What rejects and what resolves, as in Pi.** A model that is not an
   object with string `provider` and `id`, an unknown model, a row of
   another type and a context of the wrong shape raise `ModelCallError`
   (a `ValueError`; b5 turns it into the script's rejection), model first,
   then context, before the port is called. A provider without the
   operation, unconfigured auth (Pi `applyAuth`'s `Provider is not
   configured`) and classifier images for a model without image input
   are, as in Pi's `Models`, error **results** (`stopReason` `error`,
   `errorMessage`, empty `answers`/`output`): the call resolves, the row
   is an error, and no request is sent. The acceptance row's "actionable
   errors with zero transport calls" holds through the message, which
   names the provider and the operation.
3. **The port never raises for an ordinary failure.** A transport
   exception becomes an error result with its text (its type name when it
   has none), `aborted` instead of `error` once the call's `cancel` is set
   (Pi `signal.aborted`). `cancel` is also checked after the auth check
   and the context copy, right before the transport: a cancelled call
   sends nothing (review round 1). A
   `BaseException` that is not an `Exception` propagates. Error results
   take the injected clock's milliseconds.
4. **A provider result is checked and detached (pipy addition).** Pi
   trusts its providers' results; here the result becomes the child's
   durable structured output and, with b4, a ledger increment, so the
   port requires a JSON object with `stopReason`
   `stop`/`error`/`aborted`, `answers` (classifier, an object) or
   `output` (image, a list), a numeric `timestamp`, a string
   `errorMessage` when present and a `usage` that `usage_from_json`
   reads when present (an overflowing cost included, review round 1);
   anything else is the error result `Provider x returned a malformed
   <type> result: <reason>`, without usage. Result and context are copied
   through the JSON encoder and decoder the result is stored with (review
   round 3's simpler design, replacing rounds 1 and 2's own copy): any
   mapping becomes a dict, any depth the encoder takes passes, and NaN, a
   cycle, another type, an integer too long for the encoder, two keys
   that encode alike (`1` and `"1"`; a lone non-string key is encoded as
   JSON encodes it) and a value whose own methods raise while read are
   malformed. The transport gets that copy of the context, so it cannot
   change the child's stored input.
5. **The result contract (Pi `modelResult`).** `ModelCallResult` holds the
   text (`classify <provider>/<id> done`, else `... <stopReason>:
   <errorMessage or empty>`, cut to 4096 characters so a huge provider
   message cannot fail the tool result and lose the outcome and usage,
   review round 1), the whole detached result as structured
   output, `is_error` for every `stopReason` but `stop`, and the usage as
   `AgentMessageUsage` (a failed call keeps reported usage; b4 settles
   it). `tool_result(id)` is the child's `ToolExecutionResult`
   (`structured_content`, `usage`, `is_error`).
6. **Telemetry.** `ModelCallOptions.telemetry` reaches the implementation
   unchanged. A durable tool context has no telemetry field at this
   revision; b5 passes the child call's span.
7. **Python spelling (declared differences for c2).** Public names
   `models.classify` and `models.generate_images` (the summary label is
   `generate_images`), hints name `models.get_available_of_type` and
   `models.get_model_of_type() returns None`, `describe_value` is a2's
   (`None`, `a string`, `a list`, `an empty list`, `{ keys }`), a
   question's bad `type` shows as JSON with `None`/`True`/`False`, and
   Pi's "array" is "list" (`context.input must be a non-empty list of
   blocks`).
8. **No module version bump, no fixture rewrite.** Nothing in the
   codemode tool, guest, start or journal imports or changes; the
   comparison closures that list every source file (task runtime and its
   descendants) list the two new modules and are rehashed. The codemode
   journal and replay closures are unchanged.

### Pi's cases and the native tests

All in `tests/durable/test_codemode_model_calls.py`, with fake classifier
and image transports that count their calls separately. b1 has no
storage-backed path, so Memory/SQLite and crash cuts are b5/b6's.

| Pi case or contract | Native test |
| --- | --- |
| `codemode-models.test.ts` resolves a model call that failed with its result | `test_a_provider_declared_failure_resolves_with_its_value_and_marks_the_row`, `test_an_aborted_result_without_a_message_keeps_pis_text` |
| `codemode-models.test.ts` rejects a bad classifier context with the expected shape, before any request | `test_a_bad_classifier_context_rejects_with_the_expected_shape_before_any_request` (21 shapes: state, images, questions, each kind's criteria, nested paths), `test_a_bad_images_context_rejects_with_the_expected_shape_before_any_request` |
| `models.ts` `resolveModel` (provider and id only, wrong type, undefined hint) | `test_classify_resolves_a_forged_model_against_the_trusted_row`, `test_generate_images_resolves_the_trusted_row_and_returns_the_whole_output`, `test_an_unknown_or_wrong_model_rejects_before_any_request`, `test_an_image_call_names_the_image_type`, `test_the_model_is_resolved_before_the_context_is_checked` |
| `checkImagesContext` accepts an image-only input; all three question kinds | `test_an_image_only_input_is_accepted_as_pi_does`, `test_all_three_question_kinds_with_their_own_instructions_pass` |
| pi-ai `Models.classify`/`generateImages` never reject (no operation, no auth, image input, abort, transport error) | `test_a_provider_without_the_operation_gives_an_error_result_without_transport`, `test_an_unconfigured_provider_gives_an_error_result_without_transport`, `test_classifier_images_need_a_model_that_accepts_them`, `test_a_cancelled_call_is_aborted_before_any_transport`, `test_a_transport_exception_is_an_error_result_or_aborted_when_cancelled` |
| `modelResult` (whole result, summary, usage, error row) | `test_a_successful_tool_result`, `test_classify_resolves_a_forged_model_against_the_trusted_row` (cancel and telemetry identity, usage) |
| pipy additions | `test_a_malformed_provider_result_is_an_error_result` (7 shapes), `test_a_malformed_image_result_is_an_error_result`, `test_the_provider_gets_a_detached_context`; review round 1: `test_a_result_with_colliding_non_string_keys_is_malformed`, `test_a_usage_with_an_overflowing_cost_is_malformed_not_raised`, `test_a_cancel_while_the_context_is_copied_sends_nothing`, `test_a_read_only_mapping_context_reaches_the_provider_as_plain_json`, `test_an_error_whose_text_cannot_be_tested_keeps_a_message`, `test_a_huge_provider_error_keeps_its_value_and_usage_with_a_bounded_summary`, review round 2: `test_an_integer_json_cannot_encode_is_malformed_not_raised`, `test_deeply_nested_values_pass_both_ways`, `test_a_result_mapping_that_fails_to_read_is_malformed`, review round 3: `test_nested_lists_the_json_encoder_accepts_pass_both_ways`, `test_a_dead_proxy_result_is_malformed_not_raised`, `test_a_shared_value_in_a_result_is_copied_twice` |

Limits: scripts cannot call the operations before b5; no transport or
built-in row before b2/b3; the provider receives no credential from the
port (the transport resolves it from the host's auth, b2/b3); the
telemetry span is b5's to bind.

Review: Codex `gpt-6.2-sol` high. Round 1 (ISSUES, four Critical, two
Warning): integer keys coerced into a colliding string key, an
overflowing cost escaping as `OverflowError` after the paid call, a
cancel landing while the context was copied still sending, an unbounded
summary failing the tool result, read-only mappings refused, an error
text whose truth test raises; all fixed with regression tests. Round 2
(ISSUES, two Critical, one Warning, all caused by round 1's copy): an
integer the JSON encoder refuses passed the port, a depth cutoff refused
valid nested values, a mapping raising while read escaped; fixed by
dropping the cutoff, encoding the copy and treating any read failure as
malformed, with regression tests. Round 3 (ISSUES, two Critical, one
Warning, again caused by the previous repair): the recursive copy still
refused nested lists the encoder takes (on Python 3.11), a dead proxy
returned by a provider raised in the top-level type check, and the
oversized-integer test depended on the interpreter's digit limit. Second
self-inflicted round in a row, so the copy was replaced by the simpler
design above (the JSON round trip with a duplicate-key hook, every read
failure inside the guard) and the test pins the digit limit; regression
tests at 1500 nesting levels (red on the old copy on Python 3.15 too)
and for the dead proxy. Round 4 (ISSUES, one Critical, one Warning): the
nesting test's 1500 levels exceed Python 3.11's encoder (fixed: 900
levels below 3.12, where a recursive copy already fails, 1500 from 3.12,
probed on 3.11 to 3.15); a dict subclass whose own storage is empty and
whose `items()` serves another mapping encodes as `{}` on the C encoder,
declined: contexts come from the guest's JSON and provider results from
the transports' JSON parsing, both plain dicts, so the case cannot occur
in operation. No further round: no behaviour finding remained.

## DE38b2 decisions (2026-12-11)

DE38b2 delivers the classifier half of decision 4: the System One
transport (`providers/system_one.py`, Pi pi-ai `api/typesafe-system-one.ts`,
`api/system-one-shared.ts`, `api/classifier-shared.ts`), the HTTP boundary
both paid transports share (`model_operation_http.py`), the host's
registration (`model_operation_hosts.py`, Pi `providers/openrouter.ts`
`classifiers: {"typesafe-system-one"}`) and the registered OpenRouter
classifier row (`catalog_types.BUILTIN_CLASSIFIER_MODEL_ROWS`). No image
transport or row (b3), no durable host binding (c1). Decisions the worker
took:

1. **One registered row.** `openrouter/~typesafe/jev-latest` (TypeSafe:
   Jev Latest, api `typesafe-system-one`, base URL
   `https://openrouter.ai/api/v1`, text and image input, input 0.042 $/M,
   context 262144, `compat` `{imageInput: "state-image-urls",
   sendImageOptInHeader: false}`), with values from Pi's generated
   OpenRouter catalog. Pi's table is generated from OpenRouter's live
   list; pipy's catalog is hand-authored and smaller (`catalog_data`), so
   the other decision models are left out until someone needs them. The
   row is available when OpenRouter has configured auth (DE38a2
   decision 6); the public projection still omits the base URL and
   `compat`.
2. **Operation-specific files.** The classifier transport is its own
   module; the HTTP boundary (`OperationHTTP`, `OperationReply`,
   `UrllibOperationHTTP`, `cancel_token_for`) is generic so b3's image
   transport imports it unchanged; `host_model_operations(state, http=,
   identity=, clock=)` registers `classifiers={"openrouter": ...}`, where
   b3 adds `images=`. Every other provider has neither operation: the
   port's `Provider <name> does not support classification`, no request
   (a chat-only provider stays explicitly unsupported).
3. **Credentials from the host at each call.** `catalog_request_auth(state)`
   runs the existing `resolve_request_auth` for the row's provider: the
   runtime `--api-key` for its own provider (`runtime_api_key_for`, as the
   availability check), the stored credential, the environment, then
   `models.json`'s `apiKey`, `headers` and `authHeader`, and the row's own
   headers. It reads the auth store from the call's thread, as the
   catalog reads do (DE38a2 decision 8). A failed resolution or an empty
   key is the error result `No API key for provider: <provider>` without
   a request. Pi's `applyAuth` base-URL override (an OAuth credential's
   endpoint) does not apply to OpenRouter keys. A `models.json` entry for
   the provider that sets `baseUrl` moves the row's endpoint, as it moves
   the provider's chat rows (Pi's provider override), so a key or header
   configured for a gateway only goes to that gateway (review round 1);
   otherwise the row's base URL is the endpoint. The endpoint and the
   configured credentials come from one snapshot of the provider's merged
   entry per call (an injected provider, then `models.json`, then a
   dynamically registered provider, as the catalog merges them), so a
   reload in between cannot pair them wrongly and a registered OpenRouter
   gateway is honoured as availability honours it (review rounds 2 and
   3). `ModelCatalog.refresh` keeps the published file config until its
   reread replaces it, so a call during any refresh (a provider
   registration triggers one) never falls back to the built-in endpoint
   with a gateway's stored key (review round 4). The auth store is published after the catalog on a combined
   reload, so a call between the two reads the new endpoint with the old
   stored key, as a chat request does at that moment (declined in round 3:
   host semantics shared with chat, not b2's).
4. **Headers in Pi's order.** Client identity (User-Agent, OpenRouter
   attribution) below `Authorization: Bearer <key>` and `Content-Type`,
   below the image opt-in, below the configured and model headers; names
   compare without case and one spelling goes out (Pi
   `providerHeadersToRecord`). The script never supplies any of them.
5. **Wire and parse as Pi.** Body `{model, state, questions[, assets |
   images]}` as compact `JSON.stringify` bytes; a public `bool` question
   goes out with `type: "noul"` in its own key position and its answer
   comes back as `{type: "bool", probability}`; images in the row's form
   (`compat.imageInput` per field, else OpenRouter by provider id or
   `openrouter.ai` host: `image_url` parts before the state; else
   TypeSafe `assets` with the opt-in header; Clef's `images` list, at most
   four). Answers in question order with Pi's checks and texts; usage
   from `{input_tokens, output_tokens}` priced from the row (tiers
   included, OpenRouter's reported cost ignored, as Pi), kept on a
   malformed-answers error because the request was billed; a missing or
   malformed usage object leaves none.
6. **Errors.** Every failure is an error result (`aborted` once the
   call's `cancel` is set), with Pi's texts: `System One API error
   (<status>): <trimmed body>` (cut at 4000 characters, else `System One
   API returned <status>`), `System One API request failed: <reason>`,
   `System One API returned invalid JSON` (Pi shows the parser's text),
   `This operation was aborted`. Once the call is cancelled the stop
   reason is `aborted` and the message stays the error that ended the call
   (Pi: `signal.aborted` decides the reason, `formatProviderError` the
   text). **One rule keeps credentials out (review round 5).** The
   credentials are the resolved key and every configured or model header
   value, and each whitespace-separated part of one (the token of a
   configured `Authorization: Bearer` override), with at least 8 letters
   and digits; shorter ones such as `on` would match ordinary text (round
   3 asked for them too; declined, a limit). The key counts at any
   length; a key without any letter or digit has no form and is not
   compared (a limit: comparing it as it stands made JSON syntax such as
   `:` an echo, review round 6, and no provider issues such keys). Every text that would enter the result is compared
   with them in one canonical form: its letters and digits only, taken
   as it stands, with every `\uXXXX` escape decoded to a fixed point (any
   nesting depth, a backslash itself spelled `\u005c`; one linear pass on
   a stack) and control escapes (`\n`, also one decoding produces)
   dropped as separators, and decoded with control escapes kept as
   letters (a `\n` may be a backslash before an `n`). Separators, line breaks, quoting,
   padding, a number's point and exponent sign and all JSON escaping fall
   out of that form, so none of them hides a credential, and no
   spelling-specific check remains. The texts are the ones the result
   keeps: an error message (`System One API request failed: reason
   withheld, it echoes a request credential`), an error body as a whole
   before its 4000-character cut (`System One API error (<status>):
   response body withheld, it echoes a request credential`, so no prefix
   survives the cut), and the parsed usage and answers as stored (`System
   One API returned a reply that echoes a request credential`; usage that
   is itself clean stays, the call was billed). A credential in a reply
   field the result does not keep reaches nothing, so it no longer makes
   the call an error (Pi refuses nothing; native departs from Pi only as
   far as keeping credentials out needs). Nothing is ever rewritten.
   Threat model: the provider is the credential's recipient, so the rule
   guards against an accidental echo; an encoding other than JSON's
   (base64, percent or HTML escapes, a reversed key) is a provider
   deliberately publishing what it already holds and is out of scope.
   History: round 1's rewriting scrub of answers and bodies could change
   fixed answer fields, collapse keys and miss escaped echoes, so round 2
   replaced it with a refusal; round 3 replaced round 2's parse of the
   body with bounded escape decoding; round 4 added spelling after
   spelling (the credential's own JSON spellings, the trimmed key, the
   parsed answers, transport texts), which round 5 folded into this one
   canonical comparison.
7. **Redirects are refused.** `open_url_cancellable(...,
   follow_redirects=False)` (`http.py`) adds a redirect handler that
   never follows and never parses the `Location`; a 3xx reaches the
   transport as a reply, closed without reading its body (review round
   1), and becomes
   `System One API error (<status>): redirect refused`. Nothing is sent
   to the `Location`, same origin or not, so the target never sees the
   provider credential (Node's fetch follows and drops `Authorization`
   cross-origin; native refuses all, decision 4). The chat path keeps
   following redirects.
8. **One dispatch, no retry (declared difference).** Pi's
   `postClassifierRequest` retries a retryable status or transport error
   up to twice; a paid child is not replay-safe, so native sends exactly
   once and a 429, 5xx or reset is an error result. The transport is not
   a `ProviderPort`, so no chat retry path (agent turn retry, durable
   provider retry) can repeat it either.
9. **Cancellation.** `cancel_token_for(options.cancel)` bridges the call's
   event to a `CancelToken` for the one request (a watcher thread polling
   every 20 ms, joined before the call returns); the token shuts the
   socket down during the header wait or body read, as on the chat path.
   The socket gets a 300-second timeout per operation (declared
   difference: Pi's `timeoutMs` is unset), because the socket is registered
   for cancellation only after connect and the TLS handshake, which a
   stalled server could otherwise hold forever (review round 1); a timeout
   reports `Request timed out after <n>ms`.
10. **Smaller declared differences.** A token count must be a whole
    number (pipy's usage counts are integers), anything else counts 0 as
    Pi's malformed counts do; an integer beyond a float's range is not
    finite (Pi's `Infinity`); body text is cut by code points (Pi by
    UTF-16 units); bare `NaN`/`Infinity` in a reply are not JSON, as for
    `JSON.parse` (review round 1).
11. **Fixtures.** The three new modules are product sources, so every
    comparison closure that lists all of `src` lists them; `http.py`,
    `catalog_types.py` and `models_json.py` changed; the manifests are
    rehashed. No codemode
    module version bump: nothing in the guest, start or journal changed.

### Pi's cases and the native tests

All in `tests/test_native_system_one_classifier.py`, through
`classify_call` and the host's port with the registered row where the
case allows (fake `OperationHTTP` recording every request), the
transport alone for rows the catalog does not hold, and local HTTP
servers through `UrllibOperationHTTP` for redirect, cancellation and
single dispatch. b2 has no storage-backed path; Memory/SQLite and crash
cuts of a paid child are b5/b6's.

| Pi case or contract | Native test |
| --- | --- |
| `typesafe-system-one.test.ts` maps public bool questions and answers to noul; posts OpenRouter requests to `/systemone` | `test_choice_score_and_bool_go_out_as_system_one_with_bool_as_noul`, `test_without_usage_the_result_has_none` |
| sends images to OpenRouter as `image_url` parts; to TypeSafe as assets with the opt-in header; OpenRouter's form by provider, host or compat; compat per field; formats refused before sending | `test_images_go_to_openrouter_as_image_url_parts_before_the_state`, `test_an_image_only_list_and_an_empty_image_list`, `test_typesafe_assets_with_the_opt_in_header`, `test_openrouters_image_form_by_provider_host_or_compat` (3), `test_compat_overrides_the_detected_image_settings_per_field`, `test_image_formats_typesafe_does_not_accept_are_refused_before_sending`, `test_clefs_images_list_form`, `test_image_input_for_a_text_only_row_is_refused_before_sending` |
| rejects models for other classifier APIs; prototype-sensitive ids; merges headers case-insensitively | `test_a_row_of_another_classifier_api_is_refused_before_sending`, `test_prototype_sensitive_question_ids_are_kept`, `test_model_and_configured_headers_merge_case_insensitively`, `test_an_auth_header_config_sends_the_resolved_key` |
| returns malformed responses as classifier errors (usage kept); ignores malformed usage; `calculateCost` | `test_malformed_answers_are_an_error_that_keeps_the_billed_usage`, `test_answer_shapes_pi_rejects` (10), `test_malformed_usage_is_ignored`, `test_tiered_prices_apply_to_the_usage` |
| provider errors (`formatProviderError`) | `test_provider_errors_are_error_results_after_exactly_one_request` (8), `test_a_redirect_reply_is_a_provider_error` (5) |
| absent auth, credentials | `test_absent_auth_sends_nothing`, `test_a_configured_provider_whose_key_does_not_resolve_sends_nothing`, `test_the_key_comes_from_the_host_auth_store_at_each_call`, `test_no_credential_reaches_any_outcome` |
| chat-only provider unsupported | `test_a_chat_only_provider_stays_unsupported` |
| cancellation (`signal.aborted`) | `test_a_cancel_during_the_request_aborts_it`, `test_a_cancel_after_the_reply_still_aborts`, `test_a_cancel_closes_the_real_request_while_the_server_holds_it`, `test_a_call_already_cancelled_sends_nothing_through_the_port` |
| b3 row: cross-origin redirect refused, target gets no request; no duplicate dispatch | `test_a_cross_origin_redirect_is_refused_and_its_target_gets_no_request` (5 statuses), `test_a_retryable_status_is_never_sent_again` (4), `test_a_dropped_connection_is_never_sent_again`, `test_the_real_transport_posts_once_and_parses_the_answer` |
| review rounds 1 to 5 | `test_a_credential_escaped_any_number_of_times_is_found`, `test_a_credential_broken_by_separators_is_found`, `test_a_large_exponent_that_spells_a_credential_is_an_error`, `test_a_control_escape_spelled_with_unicode_escapes_is_found`, `test_a_key_without_letters_or_digits_refuses_no_clean_reply`, `test_an_escaped_credential_behind_many_backslashes_is_found`, `test_a_parsed_answer_that_spells_a_credential_is_an_error`, `test_a_transport_error_that_echoes_a_credential_is_withheld`, `test_a_padded_key_is_protected_trimmed_too`, `test_a_refresh_in_progress_keeps_the_gateway_endpoint`, `test_a_dynamically_registered_openrouter_entry_moves_endpoint_and_key`, `test_an_escaped_credential_is_found_in_any_json_shape`, `test_the_token_of_a_configured_authorization_header_is_a_credential`, `test_usage_that_carries_a_credential_is_not_kept`, `test_a_successful_answer_that_echoes_a_credential_is_an_error`, `test_an_echoed_credential_withholds_the_error_body_in_any_spelling`, `test_a_configured_base_url_moves_the_endpoint_with_its_credentials`, `test_the_endpoint_and_its_credentials_come_from_one_config_snapshot`, `test_a_stalled_error_body_reports_the_timeout`, `test_bare_nan_or_infinity_is_not_json`, `test_a_redirect_whose_body_never_comes_is_refused_at_once`, `test_a_malformed_location_is_still_a_refused_redirect` (each red on the code before its round) |
| catalog row | `test_the_registered_openrouter_system_one_row`, `tests/test_native_catalog_types.py::test_the_builtin_catalog_has_openrouters_classifier_row_and_no_image_rows_yet` |

Limits: no live provider call (c2's probe); one built-in row and no
`models.json` way to add another (DE38a2 decision 4); the durable host
does not bind the port yet (c1); no retry by design; a cancel during a
stalled connect or TLS handshake waits for the 300-second timeout; a
header credential with fewer than 8 letters and digits is not
recognised in a reply; an echo in an encoding other than JSON's (base64,
percent, HTML) is out of scope (threat model in decision 6); a raw
backslash right before a credential that itself contains `u` and four
hex digits can hide it from the decoded views (the raw view still sees
the credential unless it is also escaped); one copy of a credential
that holds both an escaped line break and a letter after a literal
backslash is missed by both decoded views (no accidental echo has
both); a key without letters or digits is not compared; a `models.json` that fails to
load drops its OpenRouter `baseUrl`, so the call goes to the built-in
endpoint with the stored key, as chat rows do and as Pi's registry
falls back to its built-ins (review round 5 asked to keep the last
valid routing; declined, host semantics shared with chat); a combined catalog and auth reload can pair the new endpoint with
the old stored key for one call (shared with chat).

Review: Codex `gpt-6.2-sol` high. Round 1 (ISSUES, three Critical, five
Warning): a successful answer could echo a credential, short header
values and a credential straddling the 4000-character cut escaped the
scrub, a `models.json` gateway key went to openrouter.ai, a refused
redirect's body was read (a held body held the call), a malformed
`Location` turned the refusal into another error, a stalled handshake was
not cancellable without a timeout, bare `NaN` passed; all fixed with
regression tests. Declined: "an aborted result keeps a non-abort
message" (Pi keeps the error's own text; the stop reason is `aborted`).
Round 2 (ISSUES, four Critical, two Warning): the endpoint and the
configured key were read from two catalog fields a reload publishes one
after the other; three findings on round 1's rewriting scrub (a short API
key inside a word survived, rewriting could change an answer's `type` or
collapse keys, a JSON-escaped echo survived), self-inflicted, so the
scrub was replaced by the simpler refusal above; a stalled error body
read as an empty reply instead of the timeout; the guide still promised
`This operation was aborted` for every cancelled call. All fixed with
regression tests. Round 3 (ISSUES, five Critical): a dynamically
registered OpenRouter entry counted for availability but not for the
endpoint and key; a credential escaped in a duplicate field or a non-JSON
body escaped the echo check; a configured bearer token alone was not a
credential; usage built from an echoed numeric credential was kept; all
fixed with regression tests (escape decoding replaces the body parse).
Declined: header credentials under 8 characters (would refuse ordinary
replies) and the catalog-then-auth publish order (host semantics shared
with chat). Round 4 (ISSUES, five Critical, two Warning): a long
backslash run outlasted the bounded escape decoding; a parsed answer in
exponent notation could spell a numeric credential; a transport error's
text was only scrubbed literally; a padded key was protected only
padded; `ModelCatalog.refresh` cleared the file config while rereading
it, so a call in that window used the built-in endpoint; the guide and
release note lacked the limits and the registered-provider precedence.
All fixed with regression tests and doc updates (commit d6b650a5, not
re-reviewed). Round 5 (baseline a7e2bcc6, covering the round-4 repair
and the simplification): before it, the spelling list was replaced by
the one canonical rule of decision 6 (three regression tests red on the
round-4 code: a credential escaped six levels deep or behind `\u005c`,
one wrapped across lines or with changed separators, a score
`7.3915824e17` spelling a numeric credential; the success case of
`test_an_escaped_credential_is_found_in_any_json_shape` now asserts that
a credential in an unkept field reaches nothing and that one escaped
twice inside a kept answer is an error). Round 5 (ISSUES, three
Critical, two Warning): a control escape produced by decoding
(`\u005c\u006e`) was kept as an `n`, and a key without letters or
digits had no canonical form; the first fixed with a regression test (a
third view keeps a decoded `n` after a literal backslash as a letter),
the second by comparing such a key as it stands. The guide promised
more than the decoded-view limit, and the release note applied the
8-character minimum to the key; both fixed. Declined: keep the last
valid routing config when `models.json` fails to load (host semantics
shared with chat and Pi, see the limits). Round 6 (baseline d0818107,
the repair delta; ISSUES, four Critical): the literal key comparison
matched JSON syntax (a key `:` made every clean reply an error) and
missed escaped copies; the literal comparison was removed again and a
key without letters or digits is a declared limit (regression test
`test_a_key_without_letters_or_digits_refuses_no_clean_reply`, red on
the round-5 repair). Declined: one credential copy mixing an escaped
line break with a letter after a literal backslash (no accidental echo
has both; a limit) and, again, the `models.json` load failure (host
semantics). Stopped after round 6: the remaining findings are contrived
spellings outside the threat model or host semantics, so returns have
diminished.

## DE38b3 decisions (2026-12-11)

DE38b3 delivers the image half of decision 4: the OpenRouter image
transport (`providers/openrouter_images.py`, Pi pi-ai
`api/openrouter-images.ts`), its registration in the host's port
(`model_operation_hosts.py`, Pi `providers/openrouter.ts`
`images: {"openrouter-images"}`) and the registered OpenRouter image rows
(`catalog_types.BUILTIN_IMAGE_MODEL_ROWS`). No durable host binding (c1).
Decisions the worker took:

1. **Four registered rows, apart from chat rows.** `black-forest-labs/flux.2-pro`
   (images only), `google/gemini-2.5-flash-image`,
   `google/gemini-3-pro-image` and `openai/gpt-5-image` (images and text),
   api `openrouter-images`, base URL `https://openrouter.ai/api/v1`, in Pi's
   catalog order with the input/output modalities and costs of Pi's
   generated OpenRouter catalog (the pin carries no generated data; the
   values are those of the hydrated `openrouter.json`, whose System One row
   matches b2's). Hand-authored and smaller than Pi's table, as b2's
   classifier row: FLUX.2 Pro and Gemini 3 Pro Image are the rows Pi's own
   tests name. They are `NativeImageModelSpec` rows of the image type; a
   chat row that accepts images stays a chat row (`image-model-data.test.ts`),
   so `models.generate_images` with a chat id is the lookup error and a
   classifier call with an image id too, before any request. Pi's
   `inputLimits` (image resizing for the conversation model's `read`
   tool) is not part of an image row here.
2. **Shared, not duplicated (simpler design for b2 and b3).** Everything
   besides wire shape and parsing moved from `providers/system_one.py` to
   `model_operation_replies.py` unchanged, parameterized by the
   transport's error label: the request headers from the host's auth
   (Pi's order), the one POST (`post_json`), the reply checks
   (`reply_object`: redirect refused, `formatProviderError` text, JSON
   object), the single credential-echo rule of b2 decision 6
   (`credential_forms`, `canonical`, `carries`, `refuse_echo`), the error
   texts and the token count. `model_operation_hosts._ConfiguredEndpoint`
   now serves both operations from one endpoint/key snapshot per call
   (b2 decision 3); OpenRouter is registered for both. The one behaviour
   added to the shared code: `post_json` sends nothing when the call is
   already cancelled (Pi's SDK refuses an aborted signal before fetching;
   until now only the port checked it, a transport used alone sent).
3. **Request as Pi's `buildParams`.** `POST <baseUrl>/chat/completions`
   (the OpenAI SDK's path; the base URL is the trusted row's or the
   provider's `models.json`/registered `baseUrl`, never the script's) with
   `{model, messages: [{role: "user", content}], stream: false,
   modalities}`: the input in order, text parts with unpaired surrogates
   dropped (`sanitizeSurrogates`), images as `image_url` data URLs;
   `["image", "text"]` when the row's output holds text, else `["image"]`.
   Headers are b2's (identity, bearer key, content type, configured and
   model headers).
4. **Output as Pi's parse.** The first choice's non-empty string `content`
   is a text block, then each `images` entry whose URL (a string or
   `{url}`) fully matches `data:([^;]+);base64,(.+)` is an image block
   `{type, mimeType, data}`, in reply order; other URLs are skipped. `id`
   becomes `responseId`; `usage` (Pi `parseUsage`: cached tokens are
   cache reads, less the reported cache writes; input is the rest of the
   prompt; priced from the row's base rates; `totalFromProvider` false).
   Response id and usage are set before the choices are read, as in Pi,
   so a malformed reply keeps the billed usage; each is checked for an
   echo on its own, so an echo in one keeps the other (review rounds 1
   and 2). No first choice (or a
   falsy one: `null`, `false`, `0`, `""`), `images` absent or `null` (or a string, which Pi iterates
   by character) is an empty success. Where Pi's read throws (no
   `choices` list, a first choice that is not an object or has no message
   object, `images` that cannot be iterated) the result is the error
   `OpenRouter Images API returned an unexpected response`.
5. **Errors, redirect, retry, cancellation: b2's.** `OpenRouter Images API
   error (<status>): <trimmed body>` (or `redirect refused`, or
   `... returned <status>`), `OpenRouter Images API returned invalid
   JSON`, `OpenRouter Images API request failed: <reason>`, `This
   operation was aborted`; a failure is `aborted` once the call's `cancel`
   is set (a cancel during the header wait or the body read ends it so;
   one during connect or the TLS handshake waits until the handshake ends
   or the socket timeout fires, decision 9; a valid reply already
   returned stays `stop`, as in Pi). One
   POST: a 429, 5xx or dropped connection is an error result, never sent
   again, and the transport is not a `ProviderPort`, so no chat retry path
   can repeat it (b2 decision 8). The echo rule covers every text the
   result keeps: the text block, each image's MIME type and data (base64
   has no backslash, so the check stays one linear scan of each), the
   response id and the usage.
6. **Declared differences.** No retry (Pi's `retryProviderRequest`); a
   600-second socket timeout per operation (the OpenAI SDK's default
   request timeout, which Pi keeps; b2's 300 seconds would cut a slow
   image model Pi waits for); error texts with the label and the trimmed
   body (Pi composes the SDK's error object: `<status>: <error JSON>` or
   the SDK's message); a token count must be a whole number (Pi coerces
   `"12"` and keeps fractions; native counts 0); an `images` entry that is
   not an object and a `url` that is not a string are skipped (Pi throws
   on a null entry and on a non-string `url`); a `usage` that is not an
   object is none (Pi prices a truthy non-object as zero usage). Pi's
   `onPayload`/`onResponse` hooks have no native counterpart.
7. **Fixtures.** The two new modules are product sources: every comparison
   closure that lists `providers/system_one.py` lists them; the manifests
   are rehashed. No codemode module version bump: nothing in the guest,
   start or journal changed.

### Pi's cases and the native tests

All in `tests/test_native_openrouter_images.py`, through
`generate_images_call` and the host's port with the registered rows where
the case allows (fake `OperationHTTP` recording every request), the
transport alone for rows the catalog does not hold, and local HTTP
servers through `UrllibOperationHTTP` for redirect, cancellation and
single dispatch. The fakes and servers are shared with b2's tests
(`tests/model_operation_http_support.py`). b3 has no storage-backed path;
Memory/SQLite and crash cuts of a paid child are b5/b6's.

| Pi case or contract | Native test |
| --- | --- |
| `openrouter-images.test.ts` returns text plus images in final output (`stream: false`, both modalities, text part) | `test_the_output_is_text_then_images_in_reply_order`, `test_the_real_transport_posts_once_and_parses_the_images` |
| image-only models must not request text output | `test_an_image_only_model_asks_for_images_only` |
| passes through abort signal and returns aborted result | `test_a_call_already_cancelled_sends_nothing`, `test_a_cancel_during_the_request_aborts_it`, `test_a_cancel_after_the_reply_still_aborts`, `test_a_cancel_closes_the_real_request_while_the_server_holds_it` |
| `provider-error-body-passthrough.test.ts` (images): status and body reason surface | `test_provider_errors_are_error_results_after_exactly_one_request` (8) |
| `image-model-data.test.ts` / `images-models.test.ts`: image rows apart from chat rows, one id with both | `test_the_registered_openrouter_image_rows`, `test_image_rows_stay_apart_from_chat_rows_that_accept_images`, `tests/test_native_catalog_types.py::test_the_builtin_catalog_has_openrouters_classifier_and_image_rows` |
| `buildParams` (mixed input in order, data URLs, trusted endpoint, `sanitizeSurrogates`, headers) | `test_mixed_text_and_image_input_goes_out_as_one_user_message_in_order` (forged URL/headers/API ignored), `test_lone_surrogates_are_dropped_from_text_parts`, `test_configured_and_resolved_headers_go_out_after_the_auth_header` |
| output parse (MIME/base64, order, skipped URLs, empty choices) | `test_only_well_formed_data_urls_become_images_in_order`, `test_no_choice_or_no_images_is_an_empty_success` (4), `test_extra_choices_are_ignored` |
| `parseUsage` | `test_usage_is_parsed_as_pi_does`, `test_absent_or_malformed_usage` (5), `test_a_malformed_payload_keeps_the_billed_usage` |
| malformed payload | `test_a_malformed_payload_is_an_error_result` (8) |
| cross-origin redirect refused, target gets no request; no duplicate dispatch | `test_a_redirect_reply_is_a_provider_error` (5), `test_a_cross_origin_redirect_is_refused_and_its_target_gets_no_request` (5), `test_a_retryable_status_is_never_sent_again` (4), `test_a_dropped_connection_is_never_sent_again` (b2's equivalents in `tests/test_native_system_one_classifier.py`) |
| configured auth, credentials | `test_absent_auth_sends_nothing`, `test_a_configured_provider_whose_key_does_not_resolve_sends_nothing`, `test_the_key_comes_from_the_host_auth_store_at_each_call`, `test_a_configured_base_url_moves_the_endpoint_with_its_credentials`, `test_no_credential_reaches_any_outcome` (11 outcomes), `test_an_echo_in_the_output_keeps_the_billed_usage` |
| unsupported provider or API | `test_an_unsupported_provider_gets_the_ports_error_without_a_request`, `test_a_row_of_another_image_api_is_refused_before_sending`, `test_a_row_without_a_base_url_is_refused_before_sending` |

Limits: no live provider call (c2's probe); four built-in rows and no
`models.json` way to add another (DE38a2 decision 4); the durable host
does not bind the port yet (c1); no retry by design; image bytes are not
decoded or checked (Pi keeps the data URL's text as it is); the reply is
read whole without a size bound, as chat replies are; a cancel during a
stalled connect or TLS handshake waits for the socket timeout; the
credential-echo rule's limits are b2's (decision 6 and its limits); a
base URL with a query string gets the path appended after the query, as
Pi's SDK (`baseURL + path`) and pipy's chat providers build it; a
combined catalog and auth reload can pair the new endpoint with the old
stored key for one call (b2's limit, shared with chat).

Review: Codex `gpt-6.2-sol` high. Round 1 (baseline 850a1211, ISSUES, two
Critical, three Warning): an echo in the response id dropped the billed
usage (fixed: the usage is kept first; regression test
`test_an_echoed_response_id_keeps_the_billed_usage`, red before); the
guide called every non-list `images` an error (fixed, with the empty
successes and the cancel rule). Declined: the endpoint and the stored
key read from two publishes of a combined reload (b2 round 3's decision,
host semantics shared with chat); a base URL with a query string (Pi's
SDK and the chat path append the same way); a valid reply after a
cancel staying `stop` (Pi resolves it; `signal.aborted` decides only a
failure's stop reason; the images were paid for), now pinned in
`test_a_cancel_after_the_reply_still_aborts`. Round 2 (baseline
ee4962d0, the repair delta; ISSUES, one Critical, three Warning): round
1's reorder dropped a clean response id when the usage echoed a
credential (self-inflicted; fixed: each field checked on its own,
regression test `test_an_echo_in_one_kept_field_keeps_the_other`, red
before); the guide's choice and cancel wording (fixed, spec decision 5
aligned). Declined again: the endpoint/stored-key pairing during a
combined reload. Both endpoints are the owner's own configuration, never
chosen by a script or a provider (the redirect rule covers those); chat
requests built in the same window pair the same way; a fix needs one
lock over `ProviderCatalogState`'s reload and every request snapshot,
host work outside this slice (recorded under the limits above). No
further round: the remaining accepted finding was a self-inflicted
repair of round 1 on an informational field, fixed with its regression
test, and the rest is documentation. Round 3 (baseline 671a37d2, the
round-2 repair; ISSUES, one Critical, two Warning): the round-2 repair
held (no finding on it). The Critical is the combined-reload
endpoint/stored-key pairing once more, declined as in rounds 1 and 2 (a
recorded limit). The two Warnings were documentation, fixed: the guide
and decision 4 list every falsy first choice (`false`, `0`, `""` as well
as `null`), and the guide and decision 5 say a cancel during connect or
the TLS handshake waits for the handshake or the socket timeout
(decision 9). No further round: no behaviour finding was accepted.

## DE38b4 decisions (2026-12-11)

DE38b4 delivers decision 8 for every nested call, the two paid children
included: `durable/tool_execution.py` (`_store_nested`),
`durable/tool_nested.py` (`returned`), `durable/live_tools.py`
(`NestedToolSummary.usage`), `tools/base.py` (`NestedToolResult.usage`)
and `agent/nested_calls.py` (the ordinary route's nested result). Pi
durable `harness/tool.ts` `settle` (`recordUsage(tx, conversationId,
"tools", call.name, nested.usage)` in the commit that writes the caller's
`NestedCallDoc`), `nestedResult` and `summaryOf`. Decisions the worker
took:

1. **One place charges.** Every path that publishes a nested result (the
   settle phase from a receipt, an abort or interruption the Harness
   writes, a caller ending its earlier attempt's calls, DE24c/DE25d) goes
   through `_store_nested`, which writes the caller's document; the charge
   is added there, in the same commit, under the name the call was made
   with (Pi's `call.name`; for the paid children the native internal name
   of decision 5), not the name the stored result carries: the abort path
   publishes a receipt without the settle phase's identity check, so a
   stored result naming another tool must not redirect the charge (review
   round 1, Critical). What is charged is read back from the stored
   output, so it is the usage after the `afterTool` hooks (Pi
   `afterHarnessResult` keeps and records `usage`), a receipt saved
   before a crash charges exactly what it stored, and a stored result
   without usage charges nothing.
2. **Exactly once.** The document write refuses a key that already has a
   result, so the charge cannot repeat with it; a reattaching caller reads
   the stored result in a commit that charges nothing; concurrent
   settlements are separate commits on the session's line, and
   `add_usage` sums them field by field with DE45c-R5's caps (`2**53 - 1`
   per counter, the largest finite float per cost). A first record's
   `totalFromProvider` stays, as Pi's `addUsage`.
3. **Nothing to the caller or the chat bucket.** Pi durable does not add a
   nested call's usage to the calling tool's result; the caller's own
   result keeps only what it reported, and is charged under its own name
   when it settles. Adding the nested spend there too would charge it
   twice. The caller gets the usage as `NestedToolResult.usage` (Pi
   `nestedResult.usage`) and the live slot as `NestedToolSummary.usage`
   (Pi `summaryOf`); the RPC nested `tool_execution_end` already carries
   the stored result with its usage.
4. **No new stored field, version or fixture.** The receipt has held the
   execution's usage since DE45c-R2 (canonical codec V5, `usage` only when
   set), so a receipt from before this change reads unchanged: one still
   waiting to settle is charged when it settles after the upgrade, one
   without usage settles without a charge, and a nested result published
   before the upgrade is not charged afterwards (no retroactive pass over
   settled calls; review round 1); nothing in the codemode start,
   guest protocol or journal changes, so the module version stays and the
   manifests change only their closure pins (rehashed).
5. **DEV-13 does not close (owner-free decision).** DEV-13 is the ordinary
   (non-durable) loop's Pi coding-agent behaviour,
   `packages/coding-agent/src/core/nested-tool-calls.ts`: the nested
   results' usage summed onto the model-issued call's tool result message,
   which then counts toward the session cost. The durable mechanism is Pi
   durable's, a ledger charge per nested call; the ordinary loop keeps no
   ledger, and doing what the coding agent does there would change its
   result messages and session files, a slice of its own. The shared part
   lands here: the ordinary route's nested result carries the usage too.
   The DEV-13 row says so.
6. **The DE45c receipt's P23 row holds.** Its one gap ("ordered usage of
   nested calls", owner DE38b4) is what this slice delivers: the gap is
   removed, the row gets a check and `test_de38b4_nested_usage` (Memory,
   SQLite, reopened SQLite), and no repair entry or commit is pinned (a
   worker branch commit is not on main). `coverage.json` keeps the row
   `OPEN` until DE45h.

### Pi's cases and the native tests

All in `tests/durable/test_de38b4_nested_usage.py`.

| Pi case or contract | Native test |
| --- | --- |
| `harness-nested-tools.test.ts` "records a nested call's usage under its tool" | `test_pis_nested_call_usage_is_recorded_under_its_tool` (Memory, SQLite) |
| `codemode-models.test.ts` "classifies through an internal tool: a nested call with its usage" (the cost: once, under the internal tool, by the Harness) | `test_pis_hidden_classify_child_is_counted_once_under_its_name` (DE38b1's `classify_call` with a fake classifier reporting Pi's `USAGE`, below a hidden child named `pi_codemode__models_classify`; the guest half is b5/b6's) |
| `harness-nested-tools.test.ts` slot summaries with `usage` (`summaryOf`) | `test_a_sigkill_between_the_childs_settlement_and_the_callers_charges_once` (the caller's live slot at the cut) |
| `settle`: two keys under one name, every counter, `cacheWrite1h`/`reasoning`, fractional costs, the first record's flag (`addUsage`) | `test_two_child_keys_under_one_tool_name_add_up_once_each` (Memory, SQLite, reopened twice) |
| absent vs zero usage | `test_absent_usage_charges_nothing_and_zero_usage_is_a_record` |
| a failed call with reported usage; no charge to the parent or chat ledger | `test_a_failed_call_with_reported_usage_is_charged_to_its_own_key`, `test_the_chat_bucket_is_the_same_with_and_without_nested_spend`, `test_a_nested_caller_does_not_take_its_calls_spend` (two levels) |
| concurrent settlement | `test_calls_settling_at_the_same_time_are_each_charged` (two caller threads, two nonzero amounts; at this revision the scheduler drives owned children one at a time, decision 7, so their settlements are successive commits; b5's concurrent dispatch keeps them separate commits on the session line) |
| the charge's key | `test_the_charge_takes_the_calls_name_not_the_stored_results` (review round 1) |
| `afterHarnessResult` keeps the hooks' `usage` | `test_after_tool_replaces_a_nested_calls_usage` |
| recovery after the receipt, before publication; the no-usage receipt | `test_a_sigkill_after_the_receipt_publishes_it_and_charges_once` (SIGKILL right after the receipt commit: neither result nor charge; resume publishes once without a second execution; reopened twice; with and without usage) |
| a cut between the child's settlement and the caller's | `test_a_sigkill_between_the_childs_settlement_and_the_callers_charges_once` (result and charge present together at the cut; the safe caller reattaches, no second execution or charge; reopened twice) |
| `nestedResult.usage` on both routes | `test_the_ordinary_route_hands_a_nested_calls_usage_to_its_caller`, `test_a_nested_result_refuses_a_usage_of_another_kind` |

Limits: the ordinary loop adds no nested usage to the session cost (DEV-13,
decision 5); truly simultaneous settlements of owned children wait for
b5's concurrent dispatch (b5 repeats the sum check there); an
interrupted call without a receipt charges nothing, as in Pi (decision 8
above: no invented cost); the guest half of the classify case is b5/b6's.

Review: Codex `gpt-6.2-sol` high. Round 1 (ISSUES, one Critical, two
Warning): the abort path publishes a receipt without the settle phase's
identity check, so charging under the stored result's tool name could
charge another tool (fixed: the call's own name, decision 1, with a
regression test that fails without it); the concurrency test's second
amount was zero (fixed: two nonzero amounts); the docs said receipts from
before the change hold no usage (fixed, decision 4). Round 2 (ISSUES, one
Warning): the acceptance row still asked b4 for overlapping settlements;
moved to b5's row, matching the limit. No further round: no behaviour
finding remained.

## DE38b5 decisions (2026-12-11)

DE38b5 delivers decisions 5 to 7 and the routing half of decision 6:
`durable/codemode_model_tools.py` (Pi `asToolCall`, `createModelTools`,
`MODEL_CALLS`, `MAX_CONCURRENT_MODEL_CALLS`), the rewrite, the public row
names and the slots in `durable/codemode_journal.py` (Pi `onCall`,
`started`, `callTool`, `modelSlot`, `releaseModelSlot`),
`CodemodeToolOptions.operations` and the hidden tools in
`durable/codemode_tool.py`, the admission check in
`durable/tool_nested.py` and the concurrent dispatch in
`durable/scheduler.py` (`_drive_owned`, `_run_owned`). Decisions the
worker took:

1. **The port comes with the options.** `DurableToolApi` has no typed
   model service, so `CodemodeToolOptions.operations` takes the
   `ModelOperationsPort` (b1) next to a2's catalog, and the extension
   binds both into the two hidden tools it installs with the `codemode`
   tool (Pi `createCodemodeExtension` installs `createModelTools()` with
   it). Only with both does the tool declare the paid globals and the
   extension install the tools; c1 binds the host's catalog and port by
   default. The two registrations belong to codemode by construction: the
   same factory makes them from the same options.
2. **Declarations, no module version bump.** The start pins
   `models.classify` and `models.generate_images` (spread) after the three
   reads and before the host's globals, in Pi's order
   (`host_globals.MODEL_CALL_GLOBALS`; `MODEL_GLOBALS` holds all five,
   `CATALOG_GLOBALS` the reads). A version-3 start without them is a2's,
   and one with them exists only from this code; a paid call's journal
   entry is an ordinary tool entry, so neither the start nor the journal
   format changes. `codemode_model_tools.py` joins the
   `task-runtime-v1`, `codemode-journal-v1` and `codemode-replay-v1`
   closures; the manifests are rehashed.
3. **The rewrite (decision 6).** `_on_call` turns a reported paid global
   into its hidden tool's call before the row, the replay match or the
   release see it, with the same id and `{model, context}` (a missing
   argument `None`). A model that is a dict with string `provider` and
   `id` keeps only those two; anything else stays as given, so the child
   refuses it with b1's message. The row shows the public name; divergence
   messages name the hidden tool (`tools.pi_codemode__models_classify(...)`,
   as Pi names `pi.codemode.models.classify`).
4. **A refused call is an error result, not an exception.** A lookup or
   validation failure (`ModelCallError`) becomes the child's error result
   with the message as an error diagnostic (`tool_error`), as the
   `codemode` tool's own refusals: an exception out of `invoke` would be an
   `invocation_exception` without the text. The script's call raises
   `ValueError` with the message (a global's error, as Pi's rejection),
   nothing was sent, and the row is an error.
5. **Slots are handed on (pipy wording of Pi's waiters).** Four per
   attempt, shared by both operations and by a reattaching replay. Pi
   decrements and resolves the first waiter, which increments again in a
   microtask, so no new call can take the freed slot in between; asyncio
   gives no such ordering, so the freeing call hands its slot to the first
   waiter directly. A waiter rechecks the end once it holds a slot and
   gives it back; the attempt's stop wakes every waiter without a slot
   (`NestedWaitCancelled`), so its row stays `running` and is shown
   `cancelled`. Ordinary tools and catalog reads never take a slot.
6. **Only the paid calls' children run side by side.** A nested call
   handed over as a leaf (`execute(..., leaf=True)`: its tool makes no
   nested calls of its own; codemode passes it for the paid calls) is
   marked for its owner (`beside`), and `_drive_owned` starts each such
   child as a task of its own (`_run_owned`: the drain's failure
   boundary, the owner's wake when it ends), reserved under the same end
   and seal checks, and ends only when none runs, so a later request
   never lacks a driver. Every other owned child, a script's ordinary
   nested tools included, still runs one at a time: tool tasks running
   one at a time is the owner's DE25e decision, revisited after DE26, and
   a tool waiting for nested calls of its own holds an executor thread,
   so running those side by side could use up the threads their
   descendants and the session's commits need (review round 1, which
   first found this with every nested child concurrent; since round 2
   every tool's `invoke` runs on a thread of its own). Concurrent
   settlements are separate commits on the session line, so b4's charge
   stays once per call. Paid calls hand over one at a time, each until
   its admission has passed, in slot order (`_model_turn`, an asyncio
   lock), so a slower handoff thread never lets a later waiter be
   admitted first (review round 1); their children still run together.
7. **The end check sits in the admission commit of a paid call
   (decision 7).** A paid call's admission transaction checks the
   attempt's stop before it creates the task; set, the commit creates
   nothing and the call ends with `NestedWaitCancelled`. The stop is not
   a commit, so it can land after that check while the commit is written
   (review round 1): the call then checks it again right before the
   child is started (no await in between), and a set stop leaves the
   child admitted but never started; the closing commit, which waits for
   the admission, ends it, so no request is sent. A stop after that
   second check is one after the start: the child runs and sees its
   cancel. Every other nested call keeps DE36 decision 4: one handed over
   before the stop is admitted and ended unrun in the closing commit (the
   closing and divergence tests of a launch held until the run finished
   pin that); Pi too checks the end only for the paid calls. A
   reattachment never checks (it admits nothing).
8. **Telemetry.** The hidden tool passes the telemetry context of the
   invocation running it (its phase span, `invocation.telemetry`) and its
   own cancel event.
9. **The image count and note stay b6's.** `countImages` and the
   unshown-image note need DE37's output path and are b6's acceptance;
   the generated-image count passed to `format_result` is still 0
   (DE38b6 passes it, [decision 1](#de38b6-decisions-2026-12-11)).

### Pi's cases and the native tests

All in `tests/durable/test_de38b5_model_children.py` (fake classifier and
image transports of one provider with their own counters and per-call
gates; Memory and SQLite through the real guest unless noted).

| Pi case or contract | Native test |
| --- | --- |
| `codemode-models.test.ts` "classifies through an internal tool: a nested call with its usage, hidden from tools and listings", "resolves a model call that failed with its result", "rejects a bad classifier context with the expected shape, before any request" | `test_pis_hidden_classify_cases` (hidden from `tools`, `ALL_TOOLS`, `search_tools`, `describe_tool`; a forged model's URL and headers neither sent nor stored; missing arguments; rows under the public name; cost once under the hidden name) |
| "runs at most four model calls at once" | `test_eight_paid_calls_run_four_at_a_time` (mixed classify and generate_images, four at once and eight in all, a catalog read and an ordinary tool answered while all four run, no fifth child then, waiters in issue order released out of order, a provider exception frees its slot, two children settling together each charged once, both buckets summed; moved from b4) |
| per-script slots | `test_each_script_has_its_own_four_slots` |
| "does not start a model call that waited for a slot after the script ended" | `test_a_waiter_released_while_the_output_spills_starts_nothing` (six calls, a journaled read, a slow spill: four requests, four children, the two waiting rows `cancelled`; `hold()` keeps the script until the four run, since a native admission after the end creates nothing, decision 7) |
| `asToolCall` | `test_a_paid_global_is_the_call_of_its_hidden_tool_with_the_same_id` |
| `createModelTools` | `test_the_hidden_tools_are_pis_internal_tools`, `test_a_child_passes_its_cancel_and_its_own_span` |
| the end between handoff and admission (decision 7) | `test_a_script_ending_before_the_admission_commit_admits_no_child` (script end, timeout, abort mark, divergence; `before` the commit: no child; `after` it, before the start: an admitted child never started, ended by the closing commit) |
| waiters admitted in slot order | `test_waiters_are_admitted_in_their_slot_order` (two slots freed together, the first waiter's handoff slowed) |
| cancellation reaches running children | `test_running_children_end_with_the_script` (the same four ends) |
| SIGKILL between admission and settlement | `test_a_sigkill_between_admission_and_settlement_runs_the_child_once` (reopened SQLite: one child, one request, one charge) |
| SIGKILL inside a slot wait | `test_a_sigkill_inside_a_slot_wait_sends_only_the_waiter_again` (reopened SQLite: the four interrupted children are not sent again, the waiter is admitted and sent once, only it is charged) |

Limits: the generated-image note and the crash matrix of b6 are b6's; a
divergence is driven through the attempt's own `_diverge` (its end goes
through the same stop as the others); only leaf children run side by
side (decision 6), so a paid child admitted while an ordinary nested
tool of the same script runs starts after it; a running child's provider
learns of the end only through its cancel event; the paid globals are
declared from the tool's options, as Pi declares them (see the
review).

Review: Codex `gpt-6.2-sol` high. Round 1 (ISSUES, three Critical, four
Warning), all checked at the source. Accepted: running every nested child
side by side could use up the executor with tools waiting for their own
children, and it changed DE25e's one-at-a-time tool tasks and the three
older tests that pin it; only leaf (paid) children run side by side now
and those tests are back as they were (decision 6). A stop landing while
the admission commit is written let the child start; the call now checks
the stop again right before the start (decision 7, the `after` cases of
the admission test fail without it). Two slots freed together could
admit the later waiter first; paid calls now hand over in slot order
(decision 6, `test_waiters_are_admitted_in_their_slot_order` fails
without it), and the eight-call test no longer fixes the start order of
two requests freed together. The codemode fixtures' difference records
now name the paid calls and their side-by-side children. Declined: the
paid globals are declared from the options without checking which tool
answers the hidden names. Pi declares them the same way
(`createCodemodeTool`, `models === false`), any extension can register
any tool name, the hidden tool's name is what a script's call is routed
to as for every tool call; binding the paid globals to a registration
check would add a resolver contract Pi does not have. The other half
does not hold natively: a nested call's authority follows the registry
and the tool's `callers`, not the seed's authorized tools, so with the
extension installed the hidden tools always answer (checked with a seed
that leaves them out: the paid call ran).

Round 2 (ISSUES, two Critical, two Warning), checked at the source.
Accepted: tool `invoke` ran on the loop's default executor
(`asyncio.to_thread`), which the session's commits share; on a one-CPU
host (five threads) the codemode call and four providers blocked until
their cancel took all of them, so the closing commit could not publish
the cancel. A tool's `invoke` now runs on a thread of its own
(`owned_call(..., own_thread=True)`, the caller's context copied as
`to_thread` does);
`test_four_blocked_children_leave_the_session_its_commits` (one CPU)
hangs without it. The closing test's echo could be admitted before the
hold, since handoffs run on threads of their own; it is now handed over
only once the hold runs. Declined: a paid child admitted before the
stop but reserved by the drain after it may still start; that is a stop
after the admission (decision 7, DE36 decision 4, as in Pi, where a
paid call past its slot check is executed whatever happens next): the
closing commit ends it and its cancel reaches the provider, and the
model port refuses a call already cancelled before sending (b1). The
second check closes only the window inside the admission's own commit,
which the acceptance names. Also declined: leaf scheduling follows the
hidden tool's name, so an extension that replaces that reserved name
with a tool making nested calls would run beside the others; with tool
invocations on threads of their own that can no longer use up the
executor, so only DE25e's in-turn order would differ, for a tool that
deliberately takes codemode's internal name (`reaches_tools` is
declared, not enforced, so it cannot tell a leaf either).

Round 3 (ISSUES, one Warning): the executor test patched only
`os.process_cpu_count`, which Python 3.11 and 3.12 lack; it now patches
`os.cpu_count` too, which those versions size the default executor by
(checked on 3.12: red without the own thread, green with it). No
Critical remained and no further round was due.

## DE38b6 decisions (2026-12-11)

DE38b6 delivers the b6 acceptance: Pi's `countImages` and the count
passed to `formatResult` (`durable/codemode_model_tools.py`
`count_images`, `durable/codemode_journal.py` `_returned`,
`_complete`), Pi's `finishRow` for a call that resolved with an error
result's value, and the crash, mismatch, row and note evidence through
the real guest. Decisions the worker took:

1. **Count each call once, live or reattached.** Pi increments
   `generatedImages` in `callTool` only, so a call a rerun answers from
   its journal entry is not counted and a resumed script that showed no
   image loses the note (or notes fewer). Native keeps the count by call
   id (`_generated`) and fills it from every keyed result the attempt
   gets, a live call's and a replay's reattachment alike (both pass
   `_returned`), so the note's count is the script's whole count after
   any restart, and no call counts twice. Declared difference for c2: a
   rerun's replayed `generate_images` calls count natively, not in Pi.
   As Pi, the count covers every image block of the structured output
   whatever its `stopReason`, and any image the script showed, its own
   included, suppresses the note.
2. **Rows of a resolved error take Pi's `finishRow`.** DE37 decision 38
   gave a returned error result's row the mapping's message also when
   the script got a value; for a structured tool without error
   diagnostics that is `Tool <name> failed`, which for a paid call's
   declared failure named the hidden tool in its row (decision 5). Pi's
   `finishRow` takes the outcome's message only when the call rejected,
   else the error diagnostics, and sets no `error` when that is empty;
   native now does the same, with the row's status taken from the
   result's `isError` (`_finish_row(..., failed=...)`). Every other row
   is unchanged (a rejected call's message is the mapping's as before).
3. **No module version bump.** Neither the start, the journal nor the
   guest protocol changes; the note and the rows are host-side
   formatting of an outcome not yet decided, and a decided outcome is
   returned unchanged. Paid calls exist only from DE38b5's unreleased
   code (as its decision 2). The `codemode-journal-v1` and
   `codemode-replay-v1` closures and the manifests that pin them are
   rehashed.
4. **Five cuts, Memory as a copy, SQLite as a SIGKILL.** The cuts:
   `gate` (the call heard, its issued count not committed), `accepted`
   (inside the fake provider's request: the unsafe child admitted and
   started), `receipt` (the nested call returned to the parent: the
   child's receipt and result committed, nothing journaled), `journal`
   (the journal commit holding the call's entry, before its delivery) and
   `result` (the stored outcome's commit). Memory has no process to
   kill, so its cut copies the committed state under the storage lock
   (`_state.detached()`, as `test_after_run.py`) and the first run goes
   on; the copy is the reopened session. SQLite runs a host process that
   SIGKILLs itself at the cut (the hook blocks after the kill). Each cut
   is resumed twice: a second host is cut again right after the stored
   outcome's commit, then a third finishes; after a `result` cut the
   second host must end normally, since the stored outcome is reused and
   never decided again. The provider logs every request to a file (on
   Memory read when the state is copied), so the count covers all three
   processes. The cut script stores its answer and the conversation's
   next codemode call reads it back: the store write of the decided
   outcome is applied once by its receipt, also after a `result` cut,
   and a diverged rerun stores nothing.
5. **The interrupted child.** Cut inside its request, the reopen ends the
   unsafe child interrupted (its `unsafe` replay policy) and never
   sends it again; the parent reattaches to the key, the script's call
   raises `ValueError` with "Tool execution interrupted; result is
   uncertain." (the child's committed `failed` outcome; a Harness error
   never resolves, DE37 decision 6), its row is an error with that text,
   and no
   usage is charged (decision 8: no invented cost).
6. **Mismatches through the pinned store.** A rerun takes the script's
   choices from the start's `store` (as the DE36 replay tests), edited
   in the reopened session after a `receipt` cut: the other operation
   at `c3`, the same operation with another context, or an extra catalog
   read that moves the paid call to id 4 (the read at id 3 is checked
   against the key `c3` before release). Each diverges before any launch:
   one child, no request, the settled child's charge only.

### Pi's cases and the native tests

All in `tests/durable/test_de38b6_model_recovery.py` (the fake transports
of `test_de38b5_model_children.py`, image answers sized by the prompt;
through the real guest).

| Pi case or contract | Native test |
| --- | --- |
| `countImages` | `test_count_images_is_pis` |
| `codemode-models.test.ts` "notes generated images the script did not show", `formatResult`'s note | `test_the_unshown_image_note_counts_every_generated_image_once` (zero, one, many, three calls, one of many shown with its saved label and block, an unrelated image shown, the script's own image; Memory and SQLite) |
| the note before the truncation | `test_the_note_is_kept_before_the_cut_of_a_long_output` (tail and `output.txt` hold it once) |
| "resolves a model call that failed with its result", `finishRow`, validation rejects | `test_declared_failures_resolve_with_error_rows_and_refusals_reject` (both operations; a declared failure's image noted) |
| crash cuts, repeated resume | `test_a_memory_cut_resumes_with_one_child_one_request_one_charge`, `test_a_sigkill_cut_resumes_with_one_child_one_request_one_charge` (five cuts each) |
| `earlier`: another call at a historical key | `test_a_historical_mismatch_admits_no_fresh_effect_on_memory`, `test_a_historical_mismatch_admits_no_fresh_effect_after_a_sigkill` (operation, context, id) |

Review: Codex `gpt-6.2-sol` high. Round 1 (ISSUES, five Warnings, all
on tests and docs, all accepted): the second SQLite host's exit is now
the one each cut expects (a kill, or a normal end after `result`, which
proves the stored outcome is reused); the cut script writes the store and
a second call reads it; the Memory test takes the request log at the
copy, not after the first host finished; the changelog and plan no
longer promise a charge for the interrupted child; the note is kept in
the preview's tail only when the token budget has room for it (as Pi).
No behaviour finding, so no further round.

Limits: the note's text keeps Pi's `models.generateImages()` spelling
(DE37's pinned output); the replayed count is a declared difference
(decision 1); a SIGKILL inside a slot wait and between admission and
settlement stay DE38b5's tests; the cut copies on Memory stand in for a
process death, which Memory cannot survive in operation.

## DE38c1 decisions (2026-12-11)

DE38c1 delivers decision 9 and the host halves of decisions 4, 5 and 7:
the unit (`durable_codemode.py`: `codemode_unit`, `explicit_wanted`,
`model_services`, `CodemodeChoice`), its installation in
`durable_host_agent.open_host_agent`, the ordinary routes' selection
(`ordinary_catalog.py`), the SDK option (`CodemodeOptions.models`,
`product_durable.py`), the public instructions
(`codemode_tool.MODELS_DESCRIPTION`, `CODEMODE_MODELS_TOOL`,
`MODELS_REVISION`; Pi `codemodeDescription(models)`) and the MCP port's
exposure (`McpToolPort.mcp_exposure`). Decisions the worker took:

1. **One unit, one place.** `open_host_agent` installs the unit after the
   extension and MCP groups and before `tool-search` for both host kinds;
   who wants it differs. The explicit hosts follow their `tool-search`
   rule (decision 9's "MCP auto-enable"): an MCP tool reachable only from
   scripts while `autoEnableCodemode` and the `codemode` built-in
   extension are on. They read no `defaultTools` (they bind every
   built-in), so their explicit selection is the ordinary routes' and
   the SDK's. The ordinary routes decide as the ordinary session
   registers code mode: a named selection (`--tools`, a modifier,
   `defaultTools`) or a `codemode` server with `autoEnableCodemode`, the
   built-in extension on (the SDK: its `codemode` option), the filters
   keeping it, no other tool owning the name. A pattern such as `*` does
   not install it (DE44l's no-probe rule for patterns stays; limit 1).
2. **The host's services by default, injected in tests.** `model_services`
   builds `TypedModelCatalog` and `host_model_operations` over one
   `ProviderCatalogState` of the process environment, auth store and
   `models.json` when the unit is installed (DE38a2 decision 1, DE38b1
   decision 1); with `models` off nothing is built. Tests replace the
   function: no live call. The session's runtime key (`--api-key`, an
   SDK profile's) is never given to it (review rounds 1-3): it belongs
   to the session's model endpoint, while a script row of the same
   provider name may name another (a custom gateway of that name, a
   model `baseUrl` override, the built-in typed rows), and the typed
   catalog has no endpoint scoping to check that. The ordinary session
   gives `--api-key` to its scripts' starting provider: a declared
   difference (limit 5).
3. **Workspace precedence, reported, nothing partial.** A tool named
   `codemode` or one of the two internal names, or an extension named
   `codemode` (which `Registry.install` would replace), keeps its place;
   the unit is not installed and one notice says why, before the runtime
   probe or any port. On the ordinary routes a tool named `codemode`
   already owns the name (DE44l round 3), so the selection does not want
   the built-in at all.
4. **The runtime probe decides, as in the ordinary session.** The unit
   is installed only when `selftest.availability()` passes; otherwise the
   probe's warning (`codemode unavailable: ...`) goes to the host's
   notices and no `codemode` is offered, so no script runs and no paid
   call can be made. A runtime that fails after the probe ends the
   script before the guest's first call (the sandbox failure). The
   explicit selection is dropped the same way (Pi's coding agent too
   registers no tool without its runtime).
5. **Public instructions.** With the `models` functions the tool's
   description inserts `MODELS_DESCRIPTION` (Pi's in Python spelling,
   with the `.submit` form and the limit of four) after the globals, as
   Pi's `codemodeDescription(models)`. The two descriptions have two
   revisions (`REVISION` unchanged for the tool without models), so the
   recovery catalog tells them apart. No module version bump: the start,
   journal and guest protocol are unchanged.
6. **`codemode.mode: "only"` refuses** (bound since DE44zb, limit 2). Pi durable has no mode; the
   coding agent's `only` hides the other tools from the model. A durable
   unit would offer them, so the ordinary routes and the SDK refuse
   `codemode` by name (DE44l's "refused, not approximated"). The
   explicit hosts never read the setting.
7. **Code-mode and deferred tools for scripts.** With the unit, the
   ordinary routes also keep the tools the ordinary filters keep
   registered that only scripts reach (`codemode` exposure, deferred
   tools without `tool_search`); MCP resource tools scripts could call
   refuse `mcp_resources` once the host installed the unit (one
   decision: a failed probe or a name clash installs nothing, so
   nothing refuses). A code-mode MCP tool the ordinary
   `tool_search` could load (Pi `searchAndLoad` loads `codemode` and
   `deferred` tools) is bound deferred, with or without the unit, so the
   durable `tool_search` loads it too; an extension's such tool still
   refuses `codemode` (bound deferred since DE44zb). The ordinary system prompt lists the
   ordinary `codemode` port (`CodemodeTool`), as the ordinary session
   lists its built-in.
8. **The port keeps its MCP exposure.** `McpToolPort.mcp_exposure` is the
   exposure the port was published with, and `mcp_tool(port)` uses it
   when the host passes none, so the port-only path no longer turns
   `codemode` into `deferred` (decision 9).
9. **The saved catalog.** The unit and the `models` switch are part of
   the bound catalog, so a store created with code mode and opened
   without it (or the reverse, also a store from before DE38c1 that a
   code-mode server now changes) follows the existing compatibility
   refusal before any provider call; nothing new is needed.
10. **DE44h.** DE44l limit 4's "codemode and code-mode MCP tools" is
    lifted; `codemode.mode: "only"` and patterns stay unbound (limits).

### Acceptance and the native tests

All in `tests/durable/test_durable_codemode_host.py` (injected catalog
and fake classifier of `test_codemode_model_calls.py`; real MCP child
process; the real guest where a script runs).

| Acceptance (c1) | Native test |
| --- | --- |
| explicit selection without MCP | `test_an_explicit_selection_without_mcp_runs_a_script` (JSON route, `--no-mcp --tools read,codemode`, a script, continued by a second print), `test_a_default_tools_setting_with_codemode_binds_it`, `test_the_sdk_codemode_option_with_models_off` |
| MCP codemode-only auto-enable | `test_a_code_mode_server_installs_the_unit_with_its_model_tools`, `test_a_code_mode_server_auto_enables_codemode` |
| auto-enable off | `test_auto_enable_off_installs_no_codemode`, `test_auto_enable_off_binds_no_codemode_on_the_ordinary_route`, `test_the_codemode_builtin_extension_off_installs_no_codemode` |
| mixed direct/deferred/hidden | `test_mixed_exposures_bind_as_declared`, `test_the_port_only_path_keeps_the_code_mode_exposure` |
| optional WASI runtime missing | `test_a_missing_runtime_installs_no_codemode_and_says_so`, `test_a_missing_runtime_drops_an_explicit_selection`, `test_a_missing_runtime_cannot_reach_a_provider`, `test_a_runtime_that_fails_at_run_time_makes_no_provider_call` |
| name collisions | `test_a_workspace_tool_keeps_its_name_and_the_unit_is_not_installed` (`codemode`, an internal name), `test_an_extension_named_codemode_keeps_its_place`, `test_an_extension_codemode_tool_wins_over_the_selection` |
| models off | `test_models_off_keeps_codemode_without_models`, `test_the_sdk_codemode_option_with_models_off` |
| tools disabled | `test_no_tools_binds_no_codemode`, `test_tools_disabled_bind_no_codemode_on_the_ordinary_route` |
| a script through headless and RPC, SQLite reopened | `test_a_script_runs_through_headless_and_the_reopen_reruns_nothing`, `test_a_script_runs_through_rpc_and_reopens` |
| hidden names absent (declaration, `tools`, `ALL_TOOLS`, search, describe, prompt) | the two script tests (`absent_everywhere`, the script's own report) |
| instructions track the option | the models-on/off tests (`MODELS_LINE` in the declared description) |
| incompatible saved catalog | `test_a_store_bound_with_codemode_refuses_another_catalog` |
| `codemode.mode: "only"` | `test_codemode_mode_only_refuses_by_name`, `test_the_sdk_refuses_codemode_mode_only` |
| runtime key, search beside code mode, resource tools (review rounds 1-3) | `test_the_scripts_models_never_get_the_runtime_key`, `test_tool_search_loads_code_mode_tools_beside_codemode`, `test_code_mode_resource_tools_refuse_with_codemode`, `test_a_missing_runtime_does_not_refuse_script_only_resources`, `test_an_extension_named_codemode_does_not_refuse_script_only_resources`; `test_code_mode_tools_tool_search_could_load_bind_deferred` is in `test_ordinary_extension_catalog.py` |

*Review round 1 (gpt-6.2-sol, base 9ef8b451): 1 Critical, 3 Warning,
all accepted.* Repairs, each with a test failing on the round-0 commit:
(1) the scripts' catalog and paid calls ignored the session's scoped
runtime key (`--api-key`, the SDK profile's); `CodemodeChoice` carries
it (not shown) to `model_services`. (2) a deferred server beside a
code-mode tool with `autoEnableCodemode` refused, since the ordinary
search can load the code-mode tool; such MCP tools are bound deferred
(decision 7). (3) resource tools only scripts could call were dropped;
they refuse `mcp_resources`. (4) the execution assertion of the
auto-enable test uses `real_runtime_skip_reason()`.

*Review round 2 (gpt-6.2-sol, base 08bb6f18): 2 Critical, 2 Warning,
all accepted.* Repairs, each with a test failing on the round-1 commit:
(1) the SDK gave the profile's runtime key to the scripts for the
profile's provider name, so a key for a caller's gateway could reach
the catalog's endpoint of that name; the SDK passes no key (limit 5).
(2) `--api-key` was bound to the provider as spelled on the command
line, while the catalog matches names exactly; it is bound to the
catalog's spelling. (3) the resource check counted script reach before
the runtime probe, so a missing runtime refused; it probes first.
(4) the CHANGELOG names the searchable code-mode MCP tools.

*Review round 3 (gpt-6.2-sol, base d3906886): 1 Critical, 3 Warning,
all accepted; simpler design (the count stayed at four).* (1) the CLI
key could still reach another endpoint of the same provider name (a
custom gateway, a model `baseUrl`); instead of scoping it per endpoint
the key is no longer given to scripts at all (decision 2, limit 5),
which also removes round 2's spelling repair. (2) the resource check
probed apart from the installation; the catalog refuses after
`open_host_agent` when the host installed the unit, so a failed probe or
an extension named `codemode` refuses nothing. (3, 4) the stale
`CodemodeChoice` docstring and the acceptance row's file reference.
Tests failing on the round-2 commit:
`test_the_scripts_models_never_get_the_runtime_key`,
`test_an_extension_named_codemode_does_not_refuse_script_only_resources`.

*Review round 4 (gpt-6.2-sol, base 760ca0c0): 1 Warning (docs),
accepted.* The credential notes name `models.json` beside the
environment and auth store. No behaviour finding: the review loop ends
here (diminishing returns).

Limits: (1) a `--tools` pattern (`*`) that keeps `codemode` does not
install it, where the ordinary session would after its probe (DE44l's
rule; DE44h keeps it as a named difference; *resolved by DE44zb: the
pattern installs it after the host's probe*); (2) `codemode.mode:
"only"` is refused, not bound (*resolved by DE44zb: the direct tools
scripts call are bound callable by tools only, Pi durable's
`modelTools: [codemode]`*); (3) the explicit hosts install the unit
only for a code-mode MCP server and keep their DE44l limit 5 (with an
agent the built-in tools are not offered, so scripts there reach the
extension and MCP tools only); (4) the runtime probe runs once per host
open (cached by the self-test); (5) scripts read the catalog's
credentials (process environment, default auth store, `models.json`):
never the session's runtime
key (`--api-key`, which the ordinary session gives its scripts'
starting provider) nor an SDK profile's `env`, `auth_path` or key.

## DE38c2 decisions (2026-12-12)

DE38c2 delivers the c2 acceptance: the pinned phase `codemode-models-v1`
(`scripts/durable_codemode_models_comparison.py`, the Pi driver
`scripts/durable_reference/cases/codemode-models.mts`, the capture
`tests/fixtures/durable/codemode-models-v1.expected.json` and its manifest),
the native comparison `tests/durable/test_codemode_models_comparison.py`,
the live probe `scripts/durable_codemode_models_probe.py` and the
capability documentation ([codemode](../codemode.md),
[durable tools](../durable-tools.md#the-pinned-codemode-models-comparison-de38c2),
[provider capabilities](../provider-catalog.md#codemode-model-operations),
[reference](../durable-reference.md#codemode-models-comparison-de38c2)).
No product code changes. Decisions the worker took:

1. **The oracle is Pi's own test, run as a capture.** The driver copies
   Pi's `modelsChat()` (the `test` provider with the classifier `judge`,
   its header, and the image model `painter`, the gate that opens 50 ms
   after four requests run) and runs the seven cases of
   `codemode-models.test.ts` through Pi's faux chat, the real VM and
   `MemoryStorage`, as the test does. The header value is a distinctive
   planted string instead of Pi's `"secret"`. The restart trace is
   `codemode.test.ts`'s counter case on Node SQLite: closed while the
   script waits in the replay-safe `hold` tool, reopened with a
   replacement `next` (`100 +` its own count), so the trace shows the
   replay answering from the journal (no executor) and the call after the
   catch-up running the replacement (`[1, 101]`, one call each). Two runs
   of the capture were byte-identical.
2. **One observation shape on both sides.** Per case: the returned value
   (the result text without the note, when that is JSON), the
   unshown-image note, the spill marker, the image blocks, `isError`, the
   details rows (`id`, `name`, `status`, `error`), the provider's
   classify and image request counts and in-flight high-water mark, the
   paid children (key, tool, model argument, task outcome and each
   settlement's `isError` and usage, read on both sides from the stored
   commit that writes the child's result to the caller's nested-call
   document, which retires with the caller), the `pi.usage.tools` ledger and `leaked`: the planted header
   value in any stored commit (every document, task and entry change: the
   start, the journal, the children's results), the result, the entries,
   the tasks or (native SQLite) the database files. Pi's commit scan was
   checked to see journaled answers (a scan for the row's name finds it).
3. **The native side runs the same scripts in Python** on Memory and
   SQLite with a provider of Pi's rows and answers (`OnlyTest` state: only
   `test` configured; the built-in typed rows after Pi's), Pi's
   `SlowTempFiles` as a first output write that opens the gate and waits
   100 ms, and the restart trace through DE36's in-process rerun cut
   after the first global's delivery.
4. **Comparison.** Exact JSON equality after the declared projections,
   with numbers as one JSON type (Pi writes `0`, native `0.0`) rounded to
   12 digits (cost sums may add in another settlement order). Each
   projection applies only to the cases it names and must change each
   of them.
5. **Declared differences, one record each** (manifest
   `declared_differences`: id, owning decision, Pi side, native side,
   the cases whose observations it projects and the scripts it changes).
   Projected: `internal-names` (decision 5), `public-names` (b1
   decision 7), `effective-model` (decision 6, b5 decision 3),
   `refusal-outcome` (b5 decision 4: a validation refusal's child task
   completes with an error result where Pi's throws and fails) and
   `error-spelling` (a2/b1 decision 7: `got undefined` is `got None`).
   Script-level: `python-scripts`, `admission-before-end` (decision 7,
   b5 decision 7: the native waiter script holds until its four
   requests run) and `restart-cut`. Not observable in these cases, each
   pinned by its own slice's tests: `builtins-shadowable` (a1 decision
   5), `absent-is-none` (decision 1), `catalog-projection` (decision 3,
   a2 decision 5), `checked-provider-result` (b1 decision 4), `no-retry`,
   `socket-timeout`, `redirects-refused` and `transport-parsing` (b2
   decisions 7–10, b3 decision 6), `ordinary-tool-serialisation` (b5
   decision 6), `replay-image-count` (b6 decision 1), `no-runtime-key`
   (c1 decision 2), `tools-pattern` and `mode-only-refused` (c1 limits 1
   and 2).
6. **What still differs is detected.** Three negative controls break the
   native side for real and must be reported: a fifth concurrent start
   (the slot limit patched to five: `four-at-once.requests.maxInFlight`),
   a leaked header (the public projection patched to keep `headers`:
   `catalog.leaked` and the script's `"headers" in one`) and a double
   charge (the settlement adds the usage twice:
   `hidden-classify.spend...cost.total`). The phase test changes the
   capture the same three ways (and the restart trace) and gets a
   mismatch (exit 1).
7. **Live probe.** `scripts/durable_codemode_models_probe.py` calls
   `classify` on `openrouter/~typesafe/jev-latest` and `generate_images`
   on `openrouter/google/gemini-2.5-flash-image` (the cheapest registered
   image row) through the host's catalog and transports when OpenRouter
   has configured auth, and prints only operation, model and
   `stopReason`, or the reason it skipped. On studio, 2026-12-12: both
   skipped, `provider openrouter has no configured auth` (no login was
   attempted).
8. **Native crash matrix, run separately** (studio, `-n 2`, 68 s, 51
   passed): DE38b6's five cuts after a paid effect on Memory and as
   SIGKILLs on SQLite (one child per key, one request, one charge, each
   resumed twice) and its six historical mismatches, DE38b5's SIGKILLs
   between admission and settlement and inside a slot wait, DE38a1's
   SIGKILLs after a global's journal commit and inside its executor,
   DE38a2's SIGKILL after a catalog answer's journal commit, and the
   other a1 cut and stop cases the selection matched.
9. **P39.** The evidence row is recorded in the
   [ledger](2026-10-19-durable-execution-evidence.md#parity-status) and
   in the [DE45 checklist](2026-12-09-durable-de45-slices.md) (with the
   DE45a worksheet's P39 evidence modules); the ledger status stays OPEN
   until the coordinator's integrated gates, as for P38.

### Acceptance and the native tests

| Acceptance (c2) | Evidence |
| --- | --- |
| pinned `codemode-models-v1` comparison with the reference workflow | `scripts/durable_codemode_models_comparison.py` over a fresh verified reference (Node v26.13.0): exit 0; `tests/durable/test_codemode_models_phase.py` (closed manifest, closure drift, malformed difference lists, unverified reference, four changed captures, runtime drift, invalid output, a planted driver, an existing output entry) |
| the seven upstream cases and the generic-global restart trace, equivalent real scripts, deterministic providers | `test_native_matches_pis_capture` (8 scripts × Memory/SQLite), `test_the_generic_global_restart_trace_matches_pis` (Memory/SQLite), `test_the_capture_has_pis_seven_cases_and_the_restart_trace` (Pi's own assertions hold in the capture) |
| ordered results/details, stopped waiters, provider counts and high-water mark, image presence/note, structured errors, redaction, per-child spend | the observation shape (decision 2), compared exactly (decision 4) |
| negative controls | `test_a_fifth_concurrent_start_is_reported`, `test_a_leaked_header_is_reported`, `test_a_double_charge_is_reported` |
| hashed manifests, declared differences individually | `codemode-models-v1.manifest.json`; `test_the_manifest_declares_each_difference_once_with_its_owner`, `test_each_projection_changes_every_case_it_names` |
| native crash matrix separately | decision 8 |
| live capability probe | `tests/durable/test_codemode_models_probe.py` (skipped without auth, one call per operation with auth, no answer, error text or credential in the report); decision 7 |

Limits: the comparison runs Pi's cases on Pi's storage (Memory, the
restart on SQLite) and native on both; the declared differences that no
case here observes rest on their slices' tests; no live call was made on
this host.

*Review round 1 (gpt-6.2-sol, base d98961a7): 1 Critical, 4 Warning,
all accepted.* (1) The phase accepted a receipt without an archive or
case results and with empty inventories; it now attests the reference as
`codemode-output-v1` does (`verified_snapshot` of
`durable_codemode_output_comparison.py`, reused, with the phase's own
sources), and `test_an_unverified_or_incomplete_reference_refuses` fails
on the round-0 script. (2) Two runs over one reference could overwrite
or remove each other's driver; it is created exclusively (`O_EXCL`, a
link included) and only the run's own file is removed. (3) The native
per-child usage was read before the settlement was committed; both sides
now read each child's settlement from the committed nested-call document
(decision 2). (4) The bad-context case compared only the row, not the
message the script caught; both scripts return it in a list, and
`error-spelling` projects the returned messages too. (5) The provider
capability notes named the wrong outcome for a model of another provider
(its lookup fails first).

*Review round 2 (base 11b84f4e): 4 Warning, all accepted.* (1) A failed
driver copy left a partial driver that refused the next run; cleanup now
starts right after the exclusive create
(`test_a_failed_driver_copy_leaves_no_driver`). (2) The native watcher
decoded any document with a `result.output` as a settlement; it matches
the nested-call family as Pi's driver does, after the leak check
(`test_only_nested_call_documents_count_as_settlements`). (3) The
incomplete-receipt fixtures lacked the pinned reference and runtime, so
the round-0 check refused them too; they now carry both and must be
refused as incomplete. (4) The provider catalog names the wrong-type
error for a registered row of any other type.

*Review round 3 (base 069e5c30): CLEAN.*

## Review decisions

- The work-order link uses the hosted documentation build's heading slug
  (`#milestone-c-full-workflows-...`), as commit `41f30c72` did for the
  DE44 spec. GitHub's Markdown view slugs the em dash differently; an
  explicit anchor would need an edit to the plan, which this spec slice
  does not own. The docs build is the reference rendering.
