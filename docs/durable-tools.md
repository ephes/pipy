# Durable tool execution (DE08)

[DE09 completed observation](durable-completed-projection.md) reads the actual
saved slot prefix and committed closed-round order, retaining native tool output
payloads without live registrations or effects. Since [DE25b1](#round-settlement-de25b1)
a terminate result no longer holds anything: the round settles in call order
when every call has a result. Graph policy beyond that stays with DE30 and
DE15/28; public product activation stays DE11/12.

## Original DE08 pre-code contract

The following records the original DE08 boundary. [DE25a tool
rounds](#tool-rounds-de25a) supersede its round admission: every call now
has a `pi.tool` version 3 task, an unoffered one included, and a sequential
round starts one call at a time. [DE25e](#concurrent-parallel-rounds-de25e)
supersedes its sequential execution and its "earliest unfinished child"
rule for parallel rounds: their calls run beside each other. The [C1 recovered-execute
continuation](#interrupted-recovered-execute-continuation-de13c1) below supersedes
its unsafe-execute hold policy for intact nonblocked intents only.

DE08 extends delivered DE07 `9f6ef9cf` on the existing native Session authority.
It is private opt-in execution; product/CLI activation remains DE11/12. The
original DE08 acceptance and all43 P rows remain whole. This contract precedes
implementation and does not itself claim executed acceptance.

Default rounds retain atomic admission of every offered real `pi.tool` version2
child. Execution is sequential in the committed round's slot order, including
unavailable calls answered without a child. Reservation, phase start and runtime
writes verify the same direct model-child/owner/conversation/assistant/call
relation. Being owned is distinct from owning live descendants. The narrow
exception never permits an arbitrary owned task or terminal live-child escape.

Only the earliest unfinished compatible child can execute. A blocked, aborted,
faulted or missing earlier receipt holds later pending children and the parent.
Unrelated conversations remain independent. The matching parent wakes from its
captured allSettled wait on the Session line after actual children settle,
including reopen and empty waits. Observers notify; they do not write the graph.
Open reconciles without dispatch; explicit resume enables acknowledged work.
Graph entry dependencies are captured on the line before its first table write;
post-write checks use those owned values plus exact staged replacements. The Tx
read-after-write restriction remains unchanged.

The model call comes from the committed assistant and saved advertised request.
It must also be currently callable through the admitted fixed registration.
Trusted immutable implementation/schema/replay descriptors default unsafe;
read-only/idempotent annotations remain unverified hints. Registration metadata
and callback code never enter the model declaration codec. No safety inference
comes from names, unchanged files, missing effect markers or output text.

Preparation uses the existing ToolExecutor parse/prepare/schema boundary. Final
arguments are detached and persisted with stable child/call idempotency identity
before any effect. Only the acknowledged fresh call continuation can initially
run an unsafe intent. Recovery from execute never prepares again: stored-safe
AND current-safe plus compatible implementation/schema/policy are required.
The explicit safe fixture must actually deduplicate applications by that stable
key, while counting all invocation attempts separately. No universal exactly-once
claim follows.

Unsafe or incompatible execute recovery becomes a validated pending blocked
checkpoint, not a new task status, terminal success, timer or self-wait. Resume
does not dispatch it. Possible effects remain inspectable even when no effect
was observed. Explicit resolution and interrupted-error continuation remain
DE10/13; nested/general extension and MCP contracts remain DE24.

An actual canonical outcome commits as a task-scoped receipt before result-entry
publication. Receipt reuse requires neither current tool resources nor another
prepare/resolve/invoke. Entry, real accounting where present and child terminal
outcome settle atomically with matching parent reconciliation. A committed
receipt survives failed publication; an uncommitted in-memory result does not.
Before-commit failure differs from commit-before-ack loss; failed owners seal and
recovery reads persisted truth.

The private versioned nativeToolOutput boundary retains the canonical outcome:
rich ordered blocks/images, native/provider correlation, details, missing versus
null structured content, flags, terminate and equality-excluded duration. Unknown
or incompatible data refuses with fixed payload-free scheduler diagnostics.
Actual tool error content belongs to the full-content product result, never to
metadata workflow fields. No auth/credential material is needed for tool fixtures.

The synchronous ToolExecutor branch (`wait_for_interrupt=None`, explicit saved
arguments) runs through DE07's owned_call. A host watcher propagates TaskSignal
only through a thread-safe cancellation event. The actual invoke and finalizers
stay phase-owned until they exit; noncooperation holds close and the SQLite path
lock. API waiter cancellation cannot detach accepted cleanup. Legacy UI executor
semantics remain unchanged. No foreign thread inspects asyncio Task/Future state.

Parent continuation consumes committed slots/results in assistant call order,
not physical result-entry order. It preserves a closed-round order index for
later context preparation, advances a new request/attempt/seed boundary and uses
per-request material memos. Recovered request/receipt phases retain their saved
identity/pricing/cache semantics. A blocked round never issues that next request.
Existing request-snapshot retention cost remains explicit DE27/28 debt; this
slice does not redesign historical request storage.

General graph/failFast/completing/cycles/background cleanup stays DE15; full
parallel/mode/addTools/handoff/termination orchestration stays DE25/30. Current
native control values cannot be silently dropped; an unsupported control blocks
the supported continuation. Full product content is distinct from the optional
metadata-first workflow archive described in session-storage.md.

## Private interface

`ToolRegistration(port, implementation, revision, replay="unsafe")` captures a
trusted fixed implementation/schema identity and its explicit replay contract.
`define_tool_task(registrations, workspace_root=absolute_path)` captures the
registry map and callable identities, returning the actual `pi.tool` version2
definition. Register that definition beside `define_generation(...)` on the same
private `TaskScheduler`. The original `generation_tasks.TOOL_TASK` remains an
admission-only token. `builtin_registrations()` marks all current native tools
unsafe; no MCP or annotation-derived contract is invented.

The admitted `DurableToolContext.call_key` is a stable task memo winner. A tool
claiming replay-safe must really deduplicate its applications by that key and
final arguments; UUID-shaped request IDs alone provide no replay contract. The
registry is a captured snapshot, not DE21/23 live reload. Current callable and
saved offered declaration must agree before preparation/effect. Hidden/codemode,
loadout/reachable-tool callbacks and unsupported sequential policies block before
calling preparation or execution. Full extension controls remain DE24/25/30.

An intent stores the real model-call input, detached final args, definition
projection, workspace binding and durable call key. `execute(arguments=...)`
revalidates final args through the existing ToolExecutor without another prepare.
Version1 `nativeToolOutput` retains a full canonical ToolExecutionOutcome and
completion time in the task receipt and committed result entry. A malformed
argument result retains its actual malformed flag without inventing a runnable
intent. Missing and explicit null structured content, rich blocks/details,
provider/native IDs and equality-excluded duration remain distinct.

## Logical round and graph boundary

Pinned Pi `generation.ts:finishToolRound` finishes the tools generation task and
creates a successor generation task. This bounded native adapter advances the
same parent through a new prepare/request/attempt/turn boundary. The paired
profile compares the logical closed round and replay/effect prefix, not task
shape equality. Exact raw task graphs remain retained. DE15 and DE28 must verify
exposed task ownership, lifecycle and graph semantics against the actual pinned
reference before whole-feature/P acceptance; this difference is not silently
normalized into a whole-graph parity claim.

The saved order index references actual result entries for every closed round,
including unavailable results that physically precede earlier calls' results.
Subsequent requests preserve all closed-round orders. Each new prepare admits a
new seed/request/attempt and distinct material memo. Recovery of an already
admitted request or receipt never re-prepares it. The existing quadratic request
snapshot format and its versioned migration/storage budget remain DE27/28 debt.

## Executable acceptance

| Original DE08 boundary | Actual executable evidence |
| --- | --- |
| Pending once; actual parent/owned-child/parent loop | Memory/SQLite full loop, atomic all-child admission then saved-order dispatch; three provider turns and unavailable-only/empty waits |
| Safe explicit fixture retry and four intersections | Actual SQLite process-death at effect; independent calls/applications tables deduplicate by persisted key and final args; current/stored policies both required |
| Unsafe intent/effect uncertainty even without observed effect | Real pre-invoke and post-effect cuts; validated pending block prevents every later call/provider request; annotation hints do not authorize replay |
| Receipt survives result-commit failure | Before/after receipt and result COMMIT, final-child before/ack/adoption faults; actual backend reads/reopen consume receipt without registry/preparer/invoker |
| Definition/policy/schema/input/owner drift fails closed | Revision/schema/missing/workspace drift, malformed/newer/wrong-key receipts, late ownership/input/abort gates and separate healthy conversation |
| Rich fidelity and unsupported controls | Canonical rich result/receipt, raw arguments, missing/null/object structured content, malformed flags; terminate holds later work rather than silently continuing |
| Real lifecycle ownership | Actual ToolExecutor invoke/finalizer, cooperative/noncooperative close and cancelled API waiter; fresh-process opener refused during held noncooperative invoke and both finalizers, admitted after exit/join |
| Actual pinned comparison | Harness tool intents/transactions/waits/results/SQLite reopen with explicit fake tool/provider seams; raw unsafe continuation differs honestly; finite declared common profile and actual CLI0/1/2 controls |

Tests live in `tests/durable/test_tool_{execution,boundaries,sqlite,faults,lifecycle,comparison}.py`.
Raw receipts remain outside git. A selected focused run is diagnostic until the
exact reviewed source passes supported-Python/Linux, full local check, strict
docs and both fresh complete reference chains. The acceptance ledger owns the
current gate disposition. Product/CLI/public completed-message projection remains
DE09–12; all43 P rows retain their original complete OPEN requirements.

Each phase's postexecution attester runs in its own fresh Python process.
Explicit pure dependency roots reproduce the modules actually loaded by the
phase, including lazy history/graph helpers, without reexecuting tool/provider
effects. Every loaded product path must belong to the closed source inventory
and match its actual module origin/hash. DE07's rejected shared-process module
contamination and DE08's rejected missing lazy-history root were distinct proof
failures; both diagnostics remain retained. Neither permits narrowing the
recorded module map or importing multiple attesters into one shared interpreter.

*Superseded by [DE25b1](#round-settlement-de25b1); kept as the record of
the stores written before it.* Terminate is retained without implementing the full termination policy. A
non-final terminated receipt holds the parent in waiting and later children in
unstarted call checkpoints; the committed receipt is the durable hold reason.
A terminated final/only call closes that round's children and leaves the
parent in validated pending/blocked instead. Neither state is completed
termination support. DE10 inspection must derive and display this retained
control hold from the round/receipt, rather than present unexplained active work.
Full all-terminate/any-handoff behavior remains DE25/30. The unused tool
checkpoint reason unsupported_control is not an admitted emitted state.

## Final-argument checkpoint (DE24a)

The `call` phase repairs the arguments (the tool's `prepare_arguments`),
validates them, runs `beforeTool`, validates its replacement and commits
the result as the intent's final arguments before the tool runs. A crash
before that intent commit replays the `call` phase, which repairs and runs
`beforeTool` again, and so does every wake of a call that a hook
[holds](durable-hooks.md#holding-a-call-for-an-answer-pi-16). Recovery from a committed intent reaches the `execute`
phase, which never repairs again or runs `beforeTool` again.

Arguments the store cannot hold, such as an integer without an exact 64-bit
float value (2^53 + 1), settle the call `invalid_arguments` with or without a
`beforeTool` hook. The tool does not run and the number is never rounded: it
may be an ID, and the call would reach another object. For the same reason the
coercion between text and numbers keeps the digits of an integer beyond 2^53,
where Pi rounds it: such a number for a string-typed parameter arrives as its
exact text.

Recovery from an intent decides in this order:

1. A receipt already stored is reused unchanged. If it is an `interrupted`
   one and the task still has live nested calls, they end first (see
   [restart and abandonment](#nested-calls-across-a-restart-de24c)).
2. Malformed receipt or progress state, and a model-issued call whose
   offered declaration, workspace or request no longer match, are held
   (`incompatible`), as is a call that would end interrupted while it owns
   task records other than its nested calls.
3. At the restart limit a call that would run again or end interrupted
   ends with a `restart_limit` error result instead; its `afterTool` hooks
   run only at exactly the limit and are skipped past it.
4. A call whose stored and current policy are both `safe`, with an
   unchanged registration (implementation, revision, schema), runs again
   with the stored final arguments. Public resume through a product
   recovery catalog also requires the whole current tool catalog to be
   unchanged; otherwise it refuses (`incompatible`).
5. Any other call, including one whose current revision or schema changed,
   settles `interrupted` without running; its `afterTool` hooks see the
   stored final arguments.

Nested calls are DE24b, DE24c and DE25d, structured output DE24d, and
execute-time resolution and executable registry tools DE24e1, the MCP and
extension mappings and output limits DE24e2a, product catalogs and the
Pi comparison case DE24e2b, host wiring of MCP servers and extensions
DE24e2c, Harness results as diagnostics DE24e2d, pi-schema coercion and
wording DE45c-R3 ([argument validation](#argument-validation-as-pi-de45c-r3)).
With an agent source, step 4 compares the stored intent with the
registration the call resolves to now (see
[resolution](#execute-time-resolution-and-registry-tools-de24e1)); a tool
that no longer resolves ends `interrupted`.
[Work orders](specs/2026-12-02-durable-de24-slices.md)

## Execute-time resolution and registry tools (DE24e1)

On a scheduler with an agent source the tool task resolves the called tool
against the agent its phase resolves for its hooks, as Pi's `resolveTool`
does: a model-issued call among the tools the model is offered
(`agent.tools`), a nested call among the tools other tools may call
(`agent.callable`, decided by each tool's `callers`, `tools` and the
selected extensions). A tool not listed there settles `tool_unavailable`
through `afterTool`, without running and without a hold. Without an agent
source the tool task's construction-time registrations resolve as before.

A registry tool can run itself: `executable_tool(ToolRegistration(port,
implementation, revision, replay), callers=..., deferred=...)` (module
`tool_resolution`) makes a `DurableTool` whose declaration is the port's
definition. Any native `ToolPort`, which extension and MCP tools are, fits.
A declaration-only `DurableTool` keeps running the construction-time
registration of its name when that registration's model declaration equals
the registry tool's; otherwise a nested call settles `tool_unavailable` and a
model-issued call is held `incompatible`, as a missing registration was
before. The model is still offered a registry tool only when the
generation's seed authorizes its declaration (DE21c); nested calls are not
limited by the seed. `nested_tools.tools()` lists the agent's callable
tools that resolve to something executable, in agent order.

Registry registrations are captured per phase, so a reinstall applies from
the next phase. `execute` recovery resolves again: it replays only when the
stored intent's descriptor (implementation, revision, schema, replay) equals
the current registration's and both policies say `safe`; a tool that no
longer resolves, or whose revision changed, ends `interrupted`. SQLite
process cuts after the intent cover all four cases.

Limits: the read-only predictions (inspection, adjudication) still read the
construction-time catalog, so they may predict `interrupted` for a registry
tool that replays when the run resumes.

**Product catalogs (DE24e2b).** A product session created or opened with an
agent source adds the agent registry's executable registry tools to the
catalog it binds (after the given or built-in registrations, which keep
their names; registry order). The stored catalog identity then covers each
registry tool's implementation, revision, replay and schema: the seed
offers them, a fresh run under a changed catalog (a redeclared MCP tool,
another revision) is refused, and recovery under the narrowed catalog
settles a changed tool `interrupted` without running. The catalog-bound
tool task runs a registry tool as the catalog captured it, and only while
the registry tool still describes the same tool; one reinstalled with
another revision is not run until the session is opened again. Without an
agent source a product catalog is unchanged. Tests:
`tests/durable/test_product_registry_tools.py`; the Pi comparison of
callers, structured output and TypeBox-shaped arguments is
`tests/durable/test_tool_callers_structured.py`
([work order](specs/2026-12-02-durable-de24-slices.md#de24e2b-acceptance)).

### Host wiring (DE24e2c)

The headless CLI (`start`, profiled `resume`), `pipy durable tui` and
`pipy durable rpc` build their product session with an agent source
(`durable_host_agent.open_host_agent`) made from what an ordinary session
loads for the workspace: the extensions the settings and project trust
admit are activated, and the servers of `mcp.json` and those the
extensions registered are started while the `mcp` built-in extension is on
and no extension replaced `/mcp`. Each extension tool becomes a registry
tool in an extension of its extension's name (`extension_tool`), each MCP
tool one in the `mcp` extension (`mcp_tool` with the configured exposure,
so `codemode` is `callers=("tools",)`); a name an earlier tool has is left
out (extension tools before MCP tools, as an ordinary session does), and
built-in names stay the catalog's. When at least one of them is
`deferred` (callable by the model only once loaded), the host installs the
`tool-search` extension last (DE34d), so the model finds and loads them
with `tool_search`; a workspace tool named `tool_search` or an extension
named `tool-search` keeps its name and the host installs none
(decision 23). `codemode` MCP tools are `callers=("tools",)`, not deferred,
and bring no `tool_search`. The product session adds them to the
catalog it binds, so a reopen with a redeclared MCP tool refuses a fresh
run (`incompatible`) and recovery replays only an unchanged `safe` tool;
MCP and extension tools default to `unsafe`, so a call cut after its
intent settles `interrupted` on resume without reaching the server.

What is bound is what exists at create or open: the servers get an ordinary
session's startup wait (10 seconds by default), and a server that connects
later or a tool added later joins at the next open. A `pipy:` line names the
servers that were still connecting. The extensions'
commands, hooks, providers, flags from the command line and UI are not part
of the durable hosts (a tool's `ctx` has no UI; its `ctx.ui.notify`, like
the activation and MCP diagnostics, is a `pipy:` line on stderr, on the
RPC's error stream, or a notice in the TUI transcript), and MCP resource
tools are not registry tools. `--no-tools` and a resume without a profile load
nothing. The host stops the servers and disposes the extensions after the
product session closed. Tests: `tests/durable/test_host_agent.py`
(headless start and resume, `--no-tools`, MCP turned off, the exposure
mapping, RPC including a reopen under a redeclared tool, the TUI in a real
PTY, and a SIGKILL right after an MCP tool's intent followed by a headless
resume) ([work order](specs/2026-12-02-durable-de24-slices.md#de24e2c-decisions));
the host's `tool_search`: `tests/durable/test_host_tool_search.py` (the
host's registry on Memory and SQLite with a reopen, headless start and
resume, an RPC reopen, a SIGKILL right after the search result followed by
a headless resume) ([work order](specs/2026-12-08-durable-de34-slices.md#de34d-acceptance)).

## MCP and extension tools, output limits (DE24e2a)

Pi has no MCP or extension tool type: an extension installs executable
registrations, MCP tools behind code mode are `callers: ["tools"]` and
loaded tools are `deferred`. Module `tool_adapters` maps native ports onto
registry tools the same way:

| Exposure | Registry tool |
| --- | --- |
| `direct` | callable by the model and by tools |
| `model-only` (extensions) | `callers=("model",)` |
| `codemode` | `callers=("tools",)` |
| `deferred` | `deferred=True`: offered once loaded, callable by tools |
| `hidden` | none (`None`): it cannot be called |

`mcp_tool(port, exposure)` takes the MCP exposure from the server
configuration (`get_mcp_tool_exposure`); without it the port's declared
exposure is used, which reads `codemode` as `deferred`.
`extension_tool(registered, port)` takes the loader's `RegisteredTool` and
the port the host built for it. Implementations are `mcp.<server>.<tool>`
and `extension.<extension>.<tool>`; the revision defaults to a SHA-256
digest of the description and the input and output schemas, so a server
that redeclares a tool makes an interrupted call end `interrupted` instead
of replaying. Both default to `replay="unsafe"`: annotations such as
`idempotentHint` are hints, never a replay contract. The registry tool's
declaration is the port's with `direct` exposure, because who may call it is
now its `callers` and `deferred`. A tool that reaches other tools
(`reaches_tools`, `prepare_loadout`) stays unsupported, as before, except
on the ordinary routes, which run an extension tool that declares
`reaches_tools` or `prepare_loadout` (`extension_tool(..., reaching=True)`
leaves both out of the registry declaration; DE44y, DE44zb: the binding
applies the ordinary loadout, `presented_registration`) and an SDK
caller's tool that declares `prepare_loadout` (DE44zj). `mcp_resource_tool(port)` maps an MCP
resource tool (implementation `mcp-resources.<tool>`; the ordinary routes
only).

A declaration is stored with the request, so its numbers must be exact 64-bit
floats. Integer `minimum`, `maximum`, `exclusiveMinimum` and
`exclusiveMaximum` move to the nearest such value (an `int64` bound by 1);
the server still checks its own. A tool with another such number in its
schema, for example in an `enum`, is not offered, and a `pipy:` line names it.

**Output limits.** `ToolRegistration(..., output_limits=OutputLimits(
max_bytes, max_lines, retain))` (Pi `outputLimits`) bounds what the model
and a calling tool read of an executed call's text, and the schema-less
value a nested call returns. An unset field keeps the native bound (50 KiB,
2000 lines, the tail); `retain="head"` keeps whole leading lines. Limits may
only lower the bound, since the stored-progress and diagnostic budgets are
sized to it. The full text stays the stored fact: a registration with
limits stores version 2 output carrying `limits`, so the bound holds after
a reopen without the registration; limits equal to the native bound are no
limits, and a tool without limits stores what it did before. Not adapted:
the reported-output window while the tool runs, and Harness results
(`blocked`, `invalid_arguments`, `interrupted`, `restart_limit`), keep the
native bound; a tool that fails (`tool_error`) gets the limits applied to
that window, so with `retain="head"` the model sees the head of the
retained tail, not of everything the tool wrote; Pi's `truncated` diagnostic stays native's
`[tool output truncated]`. Tests: `tests/durable/test_tool_mcp_extension.py`,
`tests/durable/test_tool_output_limits.py`.

## Harness results as diagnostics (DE24e2d)

A result the Harness writes itself without running the tool has Pi's
shape (`harnessError`, pin `f9a26365`): no output and one `error`
diagnostic with the result's code.

| Code | When | Message |
| --- | --- | --- |
| `tool_unavailable` | an unoffered model-issued call, or a call that does not resolve | `Tool <name> is not available` |
| `invalid_arguments` | arguments refused before or after `beforeTool`, or that the intent cannot store | Pi's `Validation failed for tool "<name>":` text ([argument validation](#argument-validation-as-pi-de45c-r3)) |
| `blocked` | a `beforeTool` block or throw | `Tool call blocked: <reason>` |
| `invalid_park` | a `beforeTool` sleep that breaks a rule ([holding a call](durable-hooks.md#holding-a-call-for-an-answer-pi-16)) | `Tool call cannot wait at its gates: <reason>` |
| `aborted` | a call an abort ended before it started, or a started call its tool task's abort settles without a receipt (DE45c-R4) | `Tool <name> was aborted` |
| `budget_exhausted` | pipy only: a call past the [ordinary tool budget](#ordinary-tool-stops-de44i) of a store that stores it | `tool budget exhausted (limit <n>)` |

- **Stored.** The tool task stores version 2 output: an empty outcome text
  and the diagnostic. The message may use a whole diagnostic's budget
  (`DIAGNOSTIC_CHARACTERS`); a longer one ends with `…`, also one longer
  than a result message holds (a tool's `prepare_arguments` error), which
  the call phase's executor shortens before it builds the result. Like
  every version 2 output it is stored in a version 2 receipt, so the result
  entry carries `nativeToolReceipt`; the completed projection publishes
  that output (empty, with the diagnostic) as `CompletedMessage.tool_output`.
  The results the generation writes itself (below) have no receipt and no
  `tool_output`.
- **The model** reads the diagnostic in the `<harness>` block after the
  (empty) output:

  ```text
  <harness>
  [error (blocked)] Tool call blocked: no
  </harness>
  ```

  Native renders the code (`[error (<code>)]`), as for every diagnostic
  since DE13b; Pi renders `[error] <message>`. This is the one declared
  difference the Pi comparison keeps for these results.
- **A nested caller** gets the same projection: an error result whose text
  carries the code, without a value.
- **Hooks.** `afterTool` sees the result without output; `ToolHookCall.code`
  names the result and `ToolHookCall.message` holds the diagnostic's
  message. The diagnostic stays while every hook leaves the result an
  error, also when a hook changes the text (the text comes before the
  block); once a hook turns the result into a success it is gone, also if
  a later hook returns an error (native hooks cannot change diagnostics,
  and a success keeps no error code); the hooks after it see no `message`,
  while `code` still names the Harness's result.
- **Abort results.** A started call's tool task settles its own abort
  result through `afterTool` (Pi's tool `abort` handler, DE45c-R4; see
  [hooks](durable-hooks.md)), with the output it reported before the
  block. The generation's abort closure writes the `aborted` and
  `tool_unavailable` results of calls without a task result (never
  started, or ended by an older pipy) as `<harness>` blocks too; their
  `details` keep `{"code": ...}`, by which the round's checks know them. A
  stored call that may have run keeps native's `interrupted` text there,
  another ending its `Tool call ended without a result`.

Not adapted: `interrupted`, `restart_limit`, `abandoned` and a nested
call's `faulted`/`orphaned` fallback keep their DE13b/DE25d texts; Pi's
`afterTool` does not run on the generation-written results (Pi writes
those of calls never started without hooks too). Tests: `tests/durable/test_tool_harness_results.py`,
`tests/durable/test_tool_callers_structured.py`.
[Work orders](specs/2026-12-02-durable-de24-slices.md#de24e2d-decisions)

## Argument validation as Pi (DE45c-R3)

The `call` phase checks a call's arguments as Pi's `validateToolArguments`
does (pi-ai `utils/validation.ts` over pi-schema, pin `f9a26365`; bridge
U49), before and after `beforeTool`, for model-issued and nested calls
(`tools/pi_schema.py`, `HarnessExecutor`):

- **Coercion** in pi-schema's three passes, copy-on-write so the call as
  the model made it is never changed (hooks still see it): an optional
  property sent as `null` that its schema refuses is dropped; TypeBox's
  conversions follow `$ref`, `const`, `enum`, the unions, `allOf`, `type`,
  items and properties (`"42"` to 42, `"3.7"` to 3 for an integer, `1` to
  `"1"` and `null` to `"null"` for a string, `"TRUE"` or `"1"` to `true`, a
  single value wrapped into a one-item array, the first union branch the
  value converts to); then primitives are coerced by `type`, also type
  lists (`""` to `null` for `["integer", "null"]`). The stored final
  arguments are the coerced ones.
- **The check** is draft 2020-12 whatever `$schema` names (Pi passes no
  draft), with pi-schema's exact `multipleOf`; a local `$ref` resolves a
  JSON Pointer or a named `$anchor`, and one that names nothing refuses
  the value at its place (also under `if`, `not` and the unions). A schema pipy wrote itself
  (`schema_mode="strict"`) stays closed where it leaves out
  `additionalProperties`, as pi-schema's `obj()` is; a foreign schema is
  plain JSON Schema.
- **The refusal** is `invalid_arguments` with Pi's text: `Validation failed
  for tool "<name>":`, a `  - <path>: <message>` line per failing keyword
  (`missing`, `unknown field`, `expected integer, got string`,
  `expected one of [...]`, ...), then `Received arguments:` and the
  arguments as JavaScript's `JSON.stringify(arguments, null, 2)` prints
  them (keys in JavaScript's order).
- **Execution** runs the arguments the intent committed, on a fresh run
  and on a replay alike: nothing checks or coerces them again (Pi's `run`
  executes what `validate` returned; `CommittedExecutor`).

`tests/durable/test_de45c_tool_arguments.py` compares 137 cases captured
from the pinned source (`scripts/durable_reference/pi_schema_arguments_capture.mts`)
and runs coerced, re-coerced and refused calls through real tool tasks on
Memory and SQLite. Limits: the keyword set is `foreign_schema`'s
(`unevaluated*`, `$dynamicRef`, references under a nested `$id` or into
another document and the formats it does not check pass), patterns are
Python's `re`, and string lengths count code points. The ordinary
(non-durable) loop keeps `validate_foreign_arguments` and the strict
validator. [Work order](specs/2026-12-09-durable-de45-slices.md#de45c-r3-and-r4-decisions)

## Nested keyed calls (DE24b)

A running durable tool calls another tool through `context.nested_tools`
(`NestedToolCalls.execute`). The durable implementation also takes a
`key`: calls without one get the keys `1`, `2`, … in the order this
invocation makes them, so a replay-safe caller that reruns after a crash
and calls in the same order reattaches to the calls it already made. An
explicit key must not be empty, contain `/`, be `__proto__` or be a
positive integer.

Each call is its own `pi.tool` task (input `kind: "nested"`, call ID
`<caller call ID>/<key>`) owned by the calling task, admitted in one commit
with the caller's `pi.tool.nested-call` document for the key. It runs the
ordinary tool phases (repair, `beforeTool`, intent, execute, `afterTool`,
receipt) on the caller's phase host and settles by writing its stored
output into that document; nothing enters the transcript. A key already
made returns that call's stored result, or waits for its task, when it
names the same tool and arguments; anything else raises `NestedCallRefused`
in the calling tool before any effect. An unsafe nested call interrupted
after its intent settles a stored `interrupted` error, which its caller
receives without the call running again. A nested result's `terminate`
does not reach the caller. A nested call that is held (`incompatible`)
gives its caller an error result instead of keeping it waiting.

## Nested calls across a restart (DE24c)

A nested call runs only while its caller runs. After a restart the caller
decides first: a replay-safe caller reruns and reattaches to its calls by
key (bridge U06 counts them below); any other caller never runs again.

- **Abandonment.** A caller that is not replay-safe creates its nested
  calls with `abandonOnRestart` (DE25d), as Pi does. The calls of a caller
  that slept or waited are kept instead
  ([Waiting for other tools](#tools-that-sleep-pi-16)). When a later scheduler
  starts reserving (an open that only inspects marks nothing), its first
  pass marks every such live call `abortReason: "restart"` and reserves
  nothing; each marked call then ends through its abort handler, or in its
  caller's recovery commit when the caller is reserved first, with the
  same result. A caller that ends without running again for another
  reason (its stored and current policies disagree, or it reached the
  restart limit) first ends every live nested call below it in the same
  commit, deepest first, as the tool abort handler would. Either way a call
  with a stored receipt keeps that result, one that may have run ends
  `{"status": "aborted", "reason": "interrupted"}` and one that never
  reached its intent ends `{"status": "aborted"}`; the caller then stores
  its own `interrupted` or `restart_limit` result.
- **Calls a rerun did not make again.** A caller that settles first ends
  the live nested calls an earlier attempt made and this one did not call
  again (plain abort, no `abortReason`), so no nested task outlives its
  caller. Calls a thread of the tool still has under way finish before the
  caller stores its result; a call started after the tool returned is
  refused.
- **Restart counting (U06).** A crash counts every running task, so it
  counts a caller waiting for a nested call and that call alike. The caller
  makes no progress while it waits, so it reaches the restart limit no
  later than its nested calls, and at the limit the model sees the caller's
  own `restart_limit` result.

## Ended nested calls, aborts and the per-call signal (DE25d)

- **Results of ended calls.** A nested call that ends without a receipt
  still writes its result into its caller's `pi.tool.nested-call` document,
  and its task's outcome carries `result: {"kind": "nested"}` (Pi's tool
  `abort` handler and `fromSlot`). The result is an error with the details
  and diagnostics the call reported so far and the Harness's diagnostic:
  `aborted` (`Tool <name> was aborted`), `interrupted` (abandoned after a
  restart once it may have run: `… was interrupted by a restart and may
  have partially run`) or `abandoned` (`… was not started: its caller ended
  with a restart`). Its output is not kept; only the model reads output.
  Since DE45c-R4 the result passes `afterTool` when the task's abort
  handler writes it; one its settling caller ends in its own commit does
  not (declared difference).
- **A caller marked while a nested call runs.** A tool task with an abort
  mark never resumes the nested calls it awaited in memory: they are marked
  with it, stop before their next phase, and end deepest first with an
  `aborted` result before their caller. A model-issued caller with a plain
  mark has its cleanup authority from it (DE43c4) and ends `aborted` with
  its own `aborted` result entry, written through `afterTool` (DE45c-R4);
  its generation's abort closes the round with it. A call it
  tries to make after the mark is refused, and nothing is left `running`.
- **The per-call signal.** `execute(..., signal=event)` stops only the
  caller's wait when the event is set: it raises `NestedWaitCancelled`, the
  call runs on, and the same key later returns its result. A signal set
  before the call admits nothing. The caller still settles only after the
  calls a thread of it has under way (Pi aborts them at settlement).
- **Read-only recovery and adjudication.** Inspection reads a caller that
  owns its nested calls (live or ended) and a live nested call itself,
  checked against its caller and the current registration as its `execute`
  recovery would (a flagged call of a caller that cannot rerun as the call
  its abandonment will end); before, both were reported `incompatible`, so
  a product resume reported a run with a live nested call as held. Once a
  scheduler has marked a call, inspection reports it `abort_requested`, as
  any marked task, until its abort ends it; a product `resume()` treats
  it as settling, not held (DE25c2). A held caller that
  owns only ended nested calls can be adjudicated (`interrupted`) or
  retried; the retried call makes its nested calls again.

**What a call acted on (`subject`, Pi 1.11).** A caller that lists its calls
keeps their arguments only cut for display. A tool can say what such a list
keeps whole: `ToolRegistration(..., subject=...)`, or a `subject` method of
its port, gets the call's final arguments (a copy of the recorded intent)
and, for a call that completed without error, its `ToolOutcome`
(`structured_output`, `details`), and returns a small JSON object. `write`
and `edit` give `{"path": ...}`. The nested result has it as `subject`, and
code mode keeps it in the call's row of `details.calls`.

- It is asked when a nested call that reached its intent settles, whatever
  its ending; never for a model-issued call. A crash before the settling
  commit asks again; a stored result is not computed again, and one stored
  by an earlier pipy has none.
- At most 1,024 characters of compact JSON. A longer value, no JSON object or
  an exception is dropped whole and reported as an `extension_error`.
- Differences from Pi: the nested result carries no `subject_dropped`
  warning, only the report says so; and a call its settling caller ends in
  its own commit has no subject, since no tool code runs there.

Deviations from Pi: the abort handler of an ended nested call runs no
`afterTool` hooks (Pi's does, below the restart limit), and a caller that
ends it in its own commit (restart limit, policy drift, settlement) does
not wait for it; a caller whose wait was cancelled still waits for that
call before it settles instead of aborting it.

## Tools that sleep (Pi 1.6)

A tool that waits for something outside, such as a build, an approval or a
rate limit, need not hold a thread. It returns a `ToolPark` instead of a
result:

```python
from pipy_harness.native.durable.tool_parks import ToolPark

class Build:
    def invoke(self, request, context):
        api = context.api
        if api.wake is None:
            job = start_build(request.arguments)
            return ToolPark(
                signals=[BUILD_DONE.key("done")],
                until=api.now() + 3_600_000,
                checkpoint={"job": job},
            )
        answer = api.read_signal(BUILD_DONE, "done")
        ...

    def cancel(self, arguments, context):
        stop_build(context.api.checkpoint["job"])
```

The call then sleeps, also across a restart, and its slot shows `sleeping`.
When a signal arrives or the time comes, the tool runs again with the same
arguments. `context.api` tells it more:

- `wake` is `None` on the first run. Later it says why the tool runs again:
  `{"reason": "signal", "signal": ..., "key": ...}`, `{"reason": "expired"}`
  when the time of a sleep on signals came first, `{"reason": "time"}`, or
  `{"reason": "tasks", "ended": [...]}` after a wait for other tools (below).
- `checkpoint` is what the tool parked with, any JSON value.
- `read_signal`, `memo` and `now` are those of the
  [task runtime](durable-task-runtime.md#signals-and-waits-for-any-task-pi-16).

A tool may sleep any number of times; every signal key serves one wait. The
`beforeTool` and `afterTool` hooks see one call. Details and diagnostics the
tool reported stay; streamed output starts empty in each run. The call's run
time counts from its first run, sleep included. So does the time of a
replay-safe call that runs again after a crash. There, as in Pi, it includes
the hooks before the run and a wait for their answer.

After a wake a nested call needs an explicit `key`, because its position no
longer says which call it is.

A park that cannot wake or breaks a rule (a sleep without a time or a signal, a
used key, a checkpoint that is not JSON, a task that is not a nested call of its
own) ends the call with the error `invalid_park`. A wait for an empty list of
calls is over at once, as in Pi.

**Waiting for other tools.** `api.start_tool(name, arguments, key=...)` starts a
nested call and returns at once with a handle. The tool can then sleep until
its calls ended:

```python
def invoke(self, request, context):
    api = context.api
    calls = [api.start_tool("research", {"topic": t}, key=t) for t in TOPICS]
    if api.wake is None:
        return ToolPark(on=[call.task_id for call in calls])
    texts = [call.result().content for call in calls]
    ...
```

The same key finds the same call in every run, so nothing starts twice.
`result()` returns the stored result, or waits while the call still runs. With
`on` the wait has a `policy`: `"allSettled"` (the default) wakes the tool when
all calls ended, `"any"` when the first did, and `"failFast"` aborts the others
as soon as one fails and wakes the tool when all ended. A call that returned an
error result did not fail in this sense; one whose tool raised did. `wake` is
then `{"reason": "tasks", "ended": [...]}` with the IDs of the calls that ended,
and the slot shows `waiting`.

Calls a tool started go on while it sleeps, whatever it sleeps for, and so does
a subagent in a conversation it created. A subagent's submission can wake the
tool with `notify` (`{"taskId": api.task_id, "key": "answered"}`) and a sleep on
`SUBMISSION_SETTLED.key("answered")`. At most eight started calls of one tool
run at the same time; the others follow. A restart keeps the calls of a
sleeping tool, also when the tool is not replay-safe. A call that was running
when the process died then follows its own replay policy: it runs again, or ends
as interrupted.

**When the tool changed meanwhile.** A new revision takes over and reads the old
checkpoint. If the tool is gone, or its declaration or implementation name
differs, the call ends with `tool_unavailable` when it wakes.

**Cleaning up.** The optional `cancel(arguments, context)` of the port runs when
a sleeping call is aborted. It also runs when a woken run was cut off and the
tool is not replay-safe, and once when a woken call reaches the restart limit. The
call ends only after `cancel` returns, and its `context.cancel_event` is never
set, so `cancel` must limit its own time. `context.api.checkpoint` is the last park's. It may
run more than once, and an error it raises is only reported. A nested call
that sleeps or slept and is still live when its caller ends is aborted first,
with its `cancel`. `cancel` does not run when the tool is gone, or when its
declaration or implementation name differs: another tool must not get this
call's arguments and checkpoint. The session reports that the call was not
cancelled; its outside work may go on and needs cleaning up by hand.

Different from Pi: a park waits only for the tool's own nested calls. Pi's tools
can also create other tasks and wait for any task; pipy's tools own no tasks but
their nested calls. Pi starts all calls at once, without the bound of eight.
While another conversation's run holds the main slot, a due wake waits for it.
Pi's check that a wrapper returns only its base's parks does not exist here.

Tests: `tests/durable/test_tool_parks.py`, `test_released_work.py` and
`test_tool_conversations.py` (Memory and SQLite, reopened stores), and
`test_parks_sigkill.py` (the process killed while a call sleeps or waits).

## Structured output and bounded text (DE24d)

After the `afterTool` hooks an executed durable call's `structured_content`
is checked against the tool's `output_schema` (Pi `finalResult`). A tool
without a schema returns no value, and a schema tool returns one on success
that matches its schema. When a result breaks this:

- a model-issued call only loses the value; its text, status and the
  model's view do not change, and the host is told through the Session's
  `on_report` sink: an `extension_error` with the running task, a
  `StructuredOutputBroken` error and the extension whose tool the call
  resolved to, when known ([Reports](durable-reports.md));
- a nested call gets an error result without the value and an
  `invalid_structured_output` diagnostic, which its caller sees.

A value nested deeper than the validator can follow under a recursive
schema (Python's recursion limit) breaks the contract the same way, with
`root: nested too deeply`, instead of failing the tool task.

Two values are left out of a call that succeeded, whose text and status stay:

- one the store cannot hold (an integer without an exact 64-bit float value).
  An MCP result then loses only its `structuredContent`; a script still gets
  the content blocks. A nested call of another tool with a schema gets the
  `invalid_structured_output` diagnostic above;
- more than 50 KB of JSON, in a model-issued call only: the model never reads
  it, and every later request's checkpoint would repeat it. `bash` returns up
  to 1 MB there. A nested call gets it whole.

A nested call of a tool without a schema gets its bounded output text as
the value (Pi `outputValue`: the text, the one image, or the list of its
items), and a schema tool's error result without a value or an error
diagnostic carries its text as a `tool_error` diagnostic. The Harness's
diagnostic is shortened to what is left of the diagnostics budget after the
tool's own and any earlier Harness diagnostic (at most its 256-character
reserve). A result with image or signed text blocks gets them unbounded as
the value.

The schema check is pi-schema's as `tools/pi_schema.py` ports it
(DE45c-R3): the message names its first error, `<path>: <message>` (for
example `count: expected number, got string`). **Deviation from the ordinary loop:** the non-durable
agent loop does not check structured content against `output_schema`; the
check is durable-only, as in Pi, where only the durable Harness has it.

**Bounding after the hooks.** A result whose text exceeds the output bound
(50 KiB or 2000 lines, plus 1 KiB and 4 lines for the notice a tool adds to
output it already cut, as `read` does), whether the tool's own or a hook's, is
stored whole as stored output version 2, whose projection shows the model its bounded
tail and `[tool output truncated]`; before DE24d such a result without
diagnostics was stored as version 1 and projected whole. Pi bounds the
stored result itself and adds a `truncated` diagnostic; native keeps the
full text as the stored fact (DE13b).

Not adapted: a Harness result (`blocked`, `invalid_arguments`,
`interrupted`, `restart_limit`) that a hook turns into a nested success
gets no output value (Pi `afterHarnessResult`), and native results carry no
usage to record (DE25).

## Tool rounds (DE25a)

A tool-calling answer starts its round in the commit that appends it (Pi
1.5 `startToolRound`). Every call gets a `pi.tool` task owned by the
generation, in call order; the round document's slots name each call's
task.

- **Unoffered calls (U46).** A call to a tool the request did not offer is
  flagged `unoffered` in its slot and in its task input. Its task never
  resolves the tool's name: it settles the `tool_unavailable` diagnostic
  `Tool <name> is not available` (DE24e2d) in the `call` phase, through `afterTool`,
  like any other Harness result. Before DE25 the generation wrote that
  result itself without a task and without `afterTool`; rounds stored that
  way still read.
- **Sequential rounds.** A round is sequential when the host setting
  `tool_execution` is `"sequential"` or an offered call names an agent tool
  that declares `execution_mode="sequential"`; an unoffered call does not
  count, as it never resolves its tool. A sequential round creates only its
  first call's task. Each time the round's tasks have settled, the
  generation's `tools` phase starts the next call, in call order, and
  waits again; only when every call has started does it close the round.
  Without an agent source a round is parallel.
- **Parallel rounds** create every task at admission, and their calls run
  beside each other ([DE25e](#concurrent-parallel-rounds-de25e)); the
  closed round's result order is the call order whatever the completion
  order.
- **Abort.** A call that has not started has no task, so an abort cannot
  launch it: the generation's abort closure writes the `aborted` Harness
  result `Tool <name> was aborted` for it, or `tool_unavailable` (`Tool
  <name> is not available`) when it was unoffered (DE24e2d). A started
  unoffered task that ended without a result gets the same
  `tool_unavailable` result. The product's `abort()` (DE43c4) aborts a
  generation waiting on its tools; `test_product_abort.py` covers it, and
  the DE22d2 case drives the closure on a real stored round.
- **A call that ends without a result.** A task that faults or is orphaned
  writes none. The round does not wait for it: when it closes, the generation
  writes the error result (`Tool call ended without a result`, or
  `tool_unavailable` for an unoffered call), and the run goes on. A store
  whose round waited for such a call continues at the next open.
- **Repeated call IDs.** A provider may use one call ID twice in an answer.
  Before the answer is stored, the later ones become `<id>_2`, `<id>_3` and so
  on. A store from before this change still reads: calls that share an ID
  take their results in turn.
- **Crash.** A committed result is never run again: after a kill in a
  sequential round's second call, the first call's effect stays single and
  the second runs again only under its stored replay rule.
- **Version 3.** `pi.tool` is version 3 (Pi 1.5). A stored version 2
  record (a round admitted before DE25, or a task created by an older
  native) migrates unchanged when the scheduler reserves it; every reader
  of stored tool tasks, inspection included, accepts both versions, and
  only a version 3 record may carry the flag. An interrupted-call
  decision audited against a version 2 task stays valid after the
  migration. A native from before DE25 refuses a store whose tasks were
  migrated (`unavailable`, without writes): the version bump has no
  downgrade path. An adjudication over a store whose header recorded a
  sequential tool as unsupported now sees a changed catalog and refuses
  `incompatible` (was `not_supported`), still without writes.

A tool whose registration declares `execution_mode="sequential"` is no
longer held `incompatible`; it runs (and recovers) like any other tool.

**Upgrade: no downgrade path.** Once a pipy with DE25a has opened a store,
its tool tasks are `pi.tool` version 3 and an older pipy refuses the store
(`unavailable`, without writes), as Pi refuses a store after its version
bump. Copy the store first if an older pipy must still read it.

Each tool's `invoke` runs on a thread of its own (DE38b5), not on the
loop's default executor that the session's commits use.

## Concurrent parallel rounds (DE25e)

A parallel round's calls run at the same time, as Pi 1.5 starts every
runnable task at once (`scheduler.ts` `#invocations`); `round_lane.py`.

- **Round lane.** When the scheduler's main drain reserves a run of a
  model-issued `pi.tool` task, it also reserves the round's other admitted
  calls (unmarked tasks of the same generation answering the same
  assistant entry), in call order, and runs them beside it. Each
  reservation is an ordinary reservation transaction with every check of
  the main slot. A call that becomes runnable while others run (a sleeper
  whose deadline arrives, an operator's retry) joins them. The lane
  ends when none of its calls runs; only then does the main drain go on,
  so the generation settles the round after every call ended. No other
  work of the round's conversation starts beside it.
- **Bound.** At most 8 calls of a round run at once (`ROUND_CONCURRENCY`);
  a ninth starts when one of the first eight ends. Pi has no bound; native
  bounds it because every running call holds a worker thread of its own.
- **Order.** Calls start in call order and complete in any order. Each
  call appends its result and runs its `afterTool` hooks as it ends, so the
  transcript holds a round's results in completion order, as in Pi. The
  round's settlement (controls, terminate, the last handoff, `maxTurns`),
  `afterTools`, the next request (Pi `orderToolResults`) and the completed
  projection read them in call order.
- **Authority.** A live earlier call no longer holds a later one
  (reservation, runtime commits, read-only recovery and an operator's
  tool retry alike). An earlier call that has its outcome still needs its
  valid result: an earlier call that was aborted alone and ends without one
  holds a later call at its next commit, which returns it to `pending`. One
  that faulted or was orphaned holds none
  ([tool rounds](#tool-rounds-de25a)). An operator's retry of a call no longer requires the
  later calls to be unstarted. A sequential round still creates its next
  call only after the earlier ones settled.
- **Sequential rounds** (host `tool_execution="sequential"` or an offered
  sequential tool) run one call at a time, unchanged.
- **Abort and close.** A conversation abort marks every call of the round;
  the fence signals each running call in whatever slot it runs, a call not
  yet started runs its abort handler without running, and the generation's
  abort closure writes results for calls never started, in call order. A
  close returns every running call to `pending`; the reopen runs it again
  under its replay rule. Pause stops the lane from starting further calls
  and waits for the running ones.
- **Crash.** A SIGKILL can leave any subset of a round's calls running.
  Each is recovered on its own: a committed result is never run again, a
  safe call cut in its effect runs again under its key, an unsafe one
  settles interrupted, and a call that had not recorded its intent runs
  once (`test_round_lane.py`).
- **Parking.** A lane call that waits for a conversation parks like the
  main run (DE31i/k). While any parked call waits for work only the main
  drain runs (an ownerless conversation), the main drain stops waiting for
  any lane and runs that work while the rounds' other calls go on; a parked foreground call holds its
  conversation, so no further call of that round starts until it ends.
- **Child conversations.** A round in a conversation an owner awaits (a
  subagent's tool round) runs on the owner's owned drain, one call at a
  time, as before (declared deviation; only the main drain runs lanes).
- **Holds.** A call held for an operator does not stop its siblings: they
  run beside it and keep their results, and the decided or retried call
  closes the round. A changed catalog (DE13e) therefore finds no unstarted
  slot in a parallel round; its refusal still guards a sequential round's
  next call and a store an older pipy wrote.
- **Events.** Live tool events keep call order: a running call's start and
  progress show once every earlier call of its round has shown its result,
  so a live stream and a replay of the same store agree. A call that runs a
  nested call shows with it (a replay has no nested calls), and a shown
  call's updates never wait. Pi shows each call's start as it starts
  (declared difference).

Nested calls a tool waits for (`nested_tools.execute`) still run one at a time
on the caller's owned
drain, except codemode's paid calls, which run their children side by side
(DE38b5).

## Round settlement (DE25b1)

When every call of a round has a result, the generation's `tools` phase
settles the round in call order (Pi 1.5 `finishToolRound`;
`round_settlement.py`):

- **Terminate.** Only a round whose *every* result sets `terminate=True`
  ends the run, with the round's tool-calling answer and without another
  request; `terminate=False` is a no-op, and a result the harness wrote
  (an unoffered call's `tool_unavailable`, an interrupted or aborted
  result) never terminates. A product run settles its inputs `done` with
  that answer and applies its final boundary; a linked retry records the
  answer as its attempt. When the agent selects `afterRun`, the run is
  held for its run-end tasks with reason `terminate` and the round's
  newest result as `last`.
- **No hold.** A terminate result no longer holds the calls after it:
  every call of the round runs, an unoffered one settles
  `tool_unavailable` in its task, and a round that does not terminate
  goes on to its `postTools` boundary and the next request. The
  generation no longer writes the `blocked` phase. A generation that a
  pipy before DE25b left `pending` in `blocked` stays held, and
  inspection still reports it `retained_terminate`; a store whose later
  calls waited behind a terminate result runs them on resume. Adjudication
  and resolution no longer refuse `retained_control` for a terminate
  result earlier in the round.
- **Turn limit.** The agent's `maxTurns` counts the run's tool rounds
  (`AgentChange(max_turns=...)`, read from the phase's agent when the
  round closes, so a change during the round applies at its end). The
  round that reaches it ends the run like a failure: a product run's
  inputs settle `unanswered` with reason `turn_limit` and detail
  `"1 turn"` / `"<n> turns"`, under `afterFailedRun`, without another
  request and without `afterRun`. Terminate takes precedence at the limit.
  Native continues a run in one generation, so its turns are the rounds
  that generation closed (a linked retry counts from the retry).
  Product runs read no agent until DE25c, so their `maxTurns` does not
  apply yet.

The generation completes with `{"entryId": <answer>}` in each case, as
Pi's generation does.

## Ordinary tool stops (DE44i)

The ordinary pipy loop stops a submission's tools after 50 invocations and
fails the run on the third malformed call in a row (`loop_policy.py`).
Pi durable has neither stop. A store created by an ordinary entry point
(`create_product_session`/`open_product_session` under
the durable policy (the default since DE44h), `pipy -p`, `--mode json`, `--mode rpc` and
plain `pipy`) stores them as the session document `pipy.tool-stops`,
`{"budget": 50, "malformed": 3}` (`tool_stops.py`), written in the
store's creation commit. A fork or clone child the ordinary binding
creates (DE44a2) copies its parent's document in its own creation commit,
so both stop alike; a new sibling gets the ordinary value. Every opener
applies a stored document, the
explicit durable SDK and `pipy durable` included, so a reopened run counts
the same way whichever surface continues it. A store without the document
(every store the explicit SDK or `pipy durable start` creates) keeps Pi's
behaviour. A store `pipy durable migrate stage` writes holds the same
document in its creation commit (DE44k), which `activate` selects
unchanged, so the ordinary routes continue a migrated session with the
built-in tools under the same stops; reverse exports only entries and the
retained store keeps its one document. A stage written before DE44k has
none: the ordinary routes and the ordinary SDK open it only when both its
stored tool catalog and the requested one are empty (staged with
`--no-tools` or `tools={}`, opened with `--no-tools` or `tools={}`); a
stage with tools refuses `tools` there. Stage it again to use tools.

- **Budget.** A model-issued call whose run (generation) already issued
  `budget` calls settles, before its arguments are checked, as a Harness
  result `budget_exhausted` with the text `tool budget exhausted (limit
  <n>)`; the tool does not run and the run goes on, so the model can
  answer. Every model-issued call takes a place, a malformed or an
  unoffered one too. The count is read in the call's first commit, so a
  call cut by a kill keeps its place.
- **Malformed calls.** When a round settles, its run's model-issued calls
  are read in call order, and each one is checked in this order: (1) a
  call that ended interrupted (killed, or cut off at the restart limit,
  also an unoffered call cut off before it was refused) resets the
  streak; (2) an unoffered call is neutral (the ordinary loop's
  unauthorized call), whatever an `afterTool` hook made of its result;
  (3) a result the Harness decided in the call phase (its receipt has no
  intent) with one error diagnostic `tool_unavailable`, `blocked` or
  `budget_exhausted` is neutral; (4) otherwise the stored
  `malformed_arguments` decides: arguments the Harness refused
  (`invalid_arguments`) or the tool's own `ToolArgumentError` add one,
  also after a hook turned the result into a success, and every other
  result resets the streak (a diagnostic a tool that ran reports changes
  nothing). When the streak reaches `malformed` at any call, also before
  a valid call later in the same round, the run ends like a failure: a
  product run's inputs settle `unanswered` with reason `tool_malformed`
  and detail `3 consecutive malformed tool calls`, under
  `afterFailedRun`, without another request. Terminate takes precedence;
  the malformed stop takes precedence over the turn limit.
- **Declared difference from Pi.** Pi durable runs tools without these
  stops. pipy keeps them on the ordinary entry points because the
  ordinary loop has them: switching a user's session to the durable
  product must not let a looping model run unbounded tools or keep
  retrying broken calls. The explicit durable SDK keeps Pi's behaviour.
- **Differences from the ordinary loop.** A malformed call takes a budget
  place (the ordinary loop gives it none); a round is atomic, so the calls
  after the third malformed one in the same round still run before the
  run ends (the ordinary loop stops at it); both counts are per run
  (generation), so a linked retry counts from its first call and the
  streak does not carry into the next submission (the ordinary session
  carries it).

Tests: `tests/durable/test_ordinary_tool_stops.py` (Memory and SQLite, a
reopened store through the explicit SDK, SIGKILL inside a tool and between
malformed calls) and `tests/durable/test_migrated_tool_stops.py` (a
migrated session: the stage's document, tools on the ordinary SDK, a
SIGKILL after activation, reverse and a second activation).

## The ordinary tool catalog (DE44l)

Under the durable policy (the default since DE44h, or `PIPY_DURABLE_DEFAULT=1`) the ordinary entry points (`pipy -p`,
`--mode json`, `--mode rpc`, plain `pipy` and the ordinary SDK's
`create_product_session`/`open_product_session`) bind the tools an
ordinary session of the same invocation would offer: the built-in tools,
the tools of the activated extensions and the tools of the configured MCP
servers, narrowed by `--tools`, `--exclude-tools`, `--no-builtin-tools`,
`--no-tools`, `-ne`/`-e`, `--no-mcp`, extension flags and the
`defaultTools` setting, as the ordinary command reads them
(`ordinary_catalog.py`). The selection is the ordinary one
(`NativeToolCapabilities` over the same ports and settings); the binding
reuses the explicit host's adapters (`durable_host_agent.open_host_agent`,
[MCP and extension tools](#mcp-and-extension-tools-output-limits-de24e2a)):
extension tools are registry tools of their extension, MCP tools of the
`pipy.mcp` extension, and the built-in `tool_search` (the `tool-search`
extension, DE34d) is bound exactly when the ordinary selection declares
it, after the ordinary MCP discovery activated it for a `deferred` server;
a deferred tool is bound when that `tool_search` can load it (the
ordinary `loadable_tools`). A tool named `tool_search` of an SDK caller or
an extension (also a `hidden` one) owns the name, so the built-in is not
bound. Code mode is bound where the ordinary session registers it
(DE38c1, [below](#durable-code-mode-in-the-hosts-de38c1)): a selection
naming `codemode`, or a server with `codemode` tools while
`autoEnableCodemode` is on; then the code-mode tools are bound for
scripts. With `autoEnableCodemode: false` or `--exclude-tools codemode`
they stay unreachable, as in the ordinary session, and are not bound,
unless `tool_search` could load them (a deferred server beside them, or
`--tools tool_search`): the ordinary search loads code-mode tools too, so
the binding offers those MCP tools to the durable `tool_search` as
deferred tools (scripts still call them), an extension's code-mode tool
too (DE44zb). The MCP resource tools (`list_mcp_resources`,
`list_mcp_resource_templates`, `read_mcp_resource`) are registry tools of
`pipy.mcp` with the exposure the ordinary session gives them (the widest
of the servers with resources; implementation `mcp-resources.<tool>`),
declared, loadable by `tool_search` or callable from scripts exactly as
in the ordinary session; their results and details are the ordinary ones
(DE44y). A deferred or code-mode tool the selection names
(`--tools +tool_search,+lazy`) is declared from the first request when the
ordinary selection declares it, and an extension tool that declares
`reaches_tools` runs: each `ctx.execute_tool` call is a keyed nested call
([DE24b](#nested-keyed-calls-de24b)) with its own intent, receipt and
admission, and the code-mode and deferred tools the filters keep are bound
for it (callable by tools, not offered to the model), so `ctx.tools`
lists what it lists in the ordinary session, each tool with its own
declaration as captured at the open (exposure, namespace, annotations,
output schema, reach; on the explicit hosts too, DE44y). An extension
tool with `prepare_loadout` presents the loadout as in the ordinary
session (DE44zb): the binding runs the ordinary loadout over the ordinary
selection, so each declared tool carries the description the ordinary
request carries, and a declaration it hides is bound callable by tools
only (not offered to the model, still reached by `ctx.execute_tool` and
scripts, as Pi durable's `modelTools` narrows the offer; a hidden
`model-only` tool is unreachable, as in the ordinary loop) and left out
of the system prompt's tool list and rules. An SDK caller's `model-only`
tool is callable by the model only (not by other tools or scripts). A
failing `prepare_loadout`
changes nothing and shows the ordinary warning once. Beside
`tool_search` with tools to load each round is presented again, as the
ordinary loop presents it when a load changes the declared tools (DE44zj,
`ordinary_loadout.RoundPresentation`): the generation's prepare runs the
ordinary loadout over the declared tools and those the run loaded, a
hidden tool is left out of that round's request (bound callable by the
model, each request deciding), and the saved request is the record a
recovered round sends again. The store's catalog then holds each tool's
own declaration, marked `presented` in the tool task's support row; for
such a row the inspection and the recovery compare a declaration without
its presented description (`tool_values.declares_alike`), and the grant
compares only the callable part. A per-round presentation removed while
a presented call is uncertain holds the run, as a changed declaration
does; a description presented by a catalog neither the run's nor the live
one presents with is left out of the recovery seed, and the run's next
requests declare the tool as both catalogs do. Beside durable code mode the
presentation is merged with the built-in `codemode`'s as the ordinary
loadout merges them, without its `Codemode:` lines (durable code mode
lists the scriptable tools in its section, DE38c1); a presenter beside
code mode and `tool_search` with tools to load together, or one that
redescribes or hides `codemode`, refuses `reaching_tools`. An SDK
caller's own tool runs its `prepare_loadout` in the selection, as the
ordinary SDK does (DE44zj); one with `reaches_tools` still refuses.
Presented once per open (not per round), the presented declarations are
the store's catalog: a reopen and a recovered run send them, and a presented description that changes between opens is taken
at the next run boundary (a recovered run does not offer a tool whose
presented description changed until then, as for any changed
declaration; a changed hidden set applies at once, as an exposure
change does). Under `codemode.mode: "only"` the `direct` tools
scripts can call are bound the same way once durable code mode is
installed, so the model is offered `codemode` and the tools scripts
cannot call; a hidden tool durable scripts could not reach (a name with
the `pi_codemode__` prefix, or one whose script identifier another tool
shares) refuses `codemode` naming it. With any extension or MCP tool the selected built-in tools are
registry tools of a first `pipy.builtin` extension, which also carries the
ordinary system prompt as prompt sections named as the ordinary loop names
them (`preamble`, `tools`, `rules`, ..., `cwd`; DE44r), so the agent's
`pi.system` rows hold what the ordinary loop records (with an agent the
generation offers the registry's tools only and sends the agent's prompt), and the
`pipy.mcp` extension adds the ordinary `<mcp_servers>` section when the
manager lists a server. Without one no agent is bound: a configured server
whose tools are all filtered out leaves a plain DE44i store. Project trust
is resolved as the ordinary startup resolves it, a global extension's
`project_trust` decision included (the terminal asks its startup question
and gives the hooks its UI, DE44u; the other routes ask nothing), and the
catalog, the provider profile and `migrate stage` read the settings of
that one decision. The catalog finalizes the extensions that decision
activated instead of activating them again (DE44u; `migrate stage`
still activates them twice). The ordinary SDK reads global
extensions only (as its ordinary form without settings), reserves its
`tools` mapping's names against extension tools, and starts MCP servers
only with `mcp=McpOptions(...)`.

```bash
pipy -p --native-provider openai-codex --native-model gpt-6.1-sol 'Greet the team'
pipy -p -c --native-provider openai-codex --native-model gpt-6.1-sol 'Again'
pipy -p --tools read,greet --native-provider openai-codex --native-model gpt-6.1-sol 'Only these'
```

- **The catalog is per run (DE44p).** It is bound in the store's
  creation commit (DE44i) and every open compares it with the
  invocation's selection. Another selection, a missing MCP server or
  extension, a server that lists other tools or a changed declaration
  takes effect at the next run boundary, as Pi durable takes the current
  tools at each prepare: an open with no live run rebinds the store's
  catalog and offered tools in its first commit; with a recovered run in
  progress the run keeps its catalog and the next run (the next prompt,
  or the queued input after the run) takes the new one. The earlier
  template stays in `bindings` with the catalog it ran with; an equal
  catalog writes nothing. Calls and results of a tool no longer offered
  stay in the history; with an agent the next request carries the
  `pi.system` removals and additions as Pi `planTools`. A store whose
  history has such rows keeps the `pipy.builtin` agent even when the new
  selection binds no extension or MCP tool. What is compared is each
  tool's name, declaration and implementation revision (DE24e2a): a
  changed extension handler with the same declaration, or an MCP tool
  that changes from `direct` to `deferred` while `tool_search` stays
  bound, is not detected and the next run uses what is configured then.
  A store without ordinary tool stops (created by the explicit durable
  SDK or `pipy durable` with tools) still refuses `tools`.
- **Recovery.** A kill before an extension or MCP call starts, or after
  its result is committed, is recovered by the next open without running
  the call again. The recovered run keeps the catalog it started with:
  under a catalog that still has each of its tools unchanged (more tools
  are fine) nothing differs; under a narrower one its next requests offer
  only the unchanged tools, a call of a withdrawn tool that had not
  started settles `tool_unavailable` (Pi `resolveTool`), and a provider
  request cut by the kill is sent again as prepared (Pi prepares the
  retry with the current tools). A compaction pending beside the recovered run whose
  summary starts the run of items the failed run kept starts it under the
  recovered catalog, narrowed the same way; the next run offers the new
  one ([DE44p limit 8](specs/2026-12-09-durable-de44-slices.md)). Extension and MCP tools are
  unsafe unless they declare otherwise, so a kill after a call's intent
  and before its result is committed settles that call `interrupted` with
  an uncertain result (it may or may not have run), as for any unsafe tool
  ([DE13c1](#interrupted-recovered-execute-continuation-de13c1)). A
  reaching tool killed after one of its calls committed its receipt is
  not run again (it is unsafe), so a committed reach never repeats; a
  kill after the caller's receipt runs nothing again (DE44y).
- **Migrated sessions.** `pipy durable migrate stage` binds the same
  catalog with the ordinary default flags (all built-ins, the workspace's
  extensions and MCP servers), so the ordinary routes continue a migrated
  session that uses them. When the branch carries system messages (prompt
  sections or tool declarations the ordinary loop recorded, also a
  compaction's system checkpoint) the agent adopts them (DE44r): it
  patches the imported sections by name and declares the tools they lack,
  as the ordinary loop does, and an imported declaration the catalog does
  not offer as declared refuses the stage (`imported_tools`, naming it).
  `reverse` exports the agent's `pi.system` rows as native system
  messages ([imported system state](durable-legacy-migration.md#imported-system-state-de44r);
  a branch written before system messages still refuses, the store led
  with the agent's first row);
  a tool result is exported without its structured content, which Pi
  leaves out of the message it stores.
- **Refused by name before any write:** an activated
  extension that registers hooks for an event the durable routes do not
  run (`extension_hooks`: `before_agent_start` beside listed MCP servers
  or with a model that takes mid-conversation system messages,
  `mcp_servers_change` beside the built-in MCP; every other event runs
  since DE44v, DE44z, DE44zc and DE44ze, see [ordinary extension hooks](durable-hooks.md#ordinary-extension-hooks-and-commands-de44v), [DE44zc](durable-hooks.md#before_agent_start-and-mcp_servers_change-de44zc), [DE44ze](durable-hooks.md#provider-request-and-header-hooks-de44ze)), an extension
  named `pipy.builtin`, `pipy.mcp` or `tool-search` (also without tools),
  a tool that presents other tools beside durable code mode and
  `tool_search` with tools to load together, or that redescribes or hides
  `codemode` (`reaching_tools`; presented since DE44zb, each round again
  beside `tool_search` and merged with code mode's presentation since
  DE44zj), an SDK caller's tool that declares `reaches_tools`
  (`reaching_tools`), an unknown extension flag (status 2, as the
  ordinary command), and in the SDK `tool_search=True` (`settings` is
  bound since DE44m; the SDK's `codemode` option installs durable code
  mode).
- **Limits.** Extension commands run since DE44v (`/mcp` and its
  changing forms since DE44za and DE44zh, print and JSON still refuse the
  changing forms; skill and prompt-template commands expand since DE44m);
  extension messages are not bound (renderers since DE44za, providers
  since DE44zd). A reaching
  tool's result carries no ordinary `nestedCalls` details (its calls are
  stored as their own keyed calls, as Pi durable stores them), no call
  waits for a server still connecting (the bound tools are those of the
  servers that connected when the session was opened; a resource tool
  call asks the servers as they are at the call, but the resource tools
  are bound only when a server with resources connected at the open),
  an SDK caller's own tool that reaches other tools refuses
  `reaching_tools` when the selection declares it (one that presents
  them runs since DE44zj), and an extension tool's
  `ctx.get_all_tools()` is empty and `ctx.set_active_tools()` is not
  available; an extension tool that calls `ctx.execute_tool` without
  declaring `reaches_tools` reaches only what the binding binds anyway
  (DE44y limits 1–4). The loadout is presented once per open (the
  declared tools do not change within one; beside `tool_search` with
  tools to load each round is presented again since DE44zj), and a migrated branch whose
  transcript declares a tool the presentation hides refuses
  `imported_tools` (DE44zb limits 4–5). A session bound with extension or MCP tools forks and clones
  with its prompt-section rows since DE44q; a startup `--fork` of a branch
  that carries system messages (from a JSONL tree or a store that copied
  one) refuses `not_supported` when the child would bind an agent
  (extension or MCP tools, or the built-in `tool_search` or `codemode`; DE44q limit 6). Migrated, such a
  session reverses only a branch that already carried the ordinary loop's
  system messages (DE44r limit 5).
  `migrate stage` activates the global extensions twice when the
  workspace has protected resources (once for the `project_trust`
  decision, then disposed, once for its catalog; DE44u limit 2). An SDK caller's or
  extension's tool named `tool_search` is its own tool and reaches no
  deferred tool. The explicit `pipy durable` commands
  keep their own host (extension tools offered without the built-ins).

Tests: `tests/durable/test_ordinary_extension_catalog.py` (print, JSON,
RPC and the SDK on Memory and SQLite, every selection flag, reopen and
refusals, SIGKILL between binding and the first call and between the
calls and the answer), `test_ordinary_catalog_drift.py` (DE44p: each
selection flag, servers and extensions dropped and added back, a changed
server and declaration, code mode and `tool_search` at run boundaries,
SIGKILL across the boundary under a wider and a narrower catalog) and
`test_adoption_rehearsal.py` (one built-in, one
extension and one MCP call per mode on the fresh and migrated paths).

## Round controls (DE25b2)

A tool's `ToolExecutionResult` may carry two more controls besides
`terminate` (Pi `ToolControl`, bridge U42). They ride on the stored tool
result (`AgentToolResultMessage.add_tools` / `.handoff`, never sent to a
provider; the canonical codec stores each only when set, so results
without controls encode as before) and apply when the round settles, in
call order, before its ending:

- **`add_tools=("name", ...)`** loads tools for the conversation's agent
  (Pi `addTools`): a stored `tools` list gets each missing name appended,
  a `modelTools` list or edit gets them added. The next request offers
  them. A generation without an agent source writes nothing, since nothing
  reads the list.
- **`handoff="text"`** starts a new context: the round writes a `pi.reset`
  entry that heads itself with the text as its user message. The last
  handoff in call order wins. The run continues in that context (the next
  request sends only the reset's message and what follows), or ends there
  when the round terminates (its `afterRun` summary's `last` is the reset)
  or reaches the turn limit. The reset precedes every queued item the
  boundary places, so a queued write with an older head settles `stale`.

Controls apply only to a model-issued call's completed result: a result
the harness writes (unoffered, interrupted, aborted) has none, a nested
call's result drops them (Pi `nestedResult`), and a failed ending that
carries one is refused like `terminate`. A crash before the settling
commit applies them once after the reopen, from the stored results. The
ordinary (non-durable) loop does not apply `add_tools` or `handoff`.

Not adapted yet: an `afterTool` hook cannot set controls (the native
`AgentToolResultTransform` has no control fields, also not `terminate`),
and extension tools (`extension_types.ToolExecutionResult`) cannot return
`add_tools` or `handoff`. Pi stores the control in the tool task's result
(`{kind, entryId, control}`); native reads it from the stored result
entry, which the same commit writes.

Product runs take an agent source (DE25c1); still open: the hold of a handed-over retry (DE25c2).
[Work orders](specs/2026-12-02-durable-de25-slices.md)

## Explicit operator new-attempt authorization (DE10)

[Private recovery operations](durable-inspection.md) do not make an old unsafe
intent safe. ANY receipt on pending blocked, even malformed or intent=None after
failed settlement, is held-needs-later-repair: no retry, settlement handler,
mutation or task-document retirement. Existing actual still-settle receipt reuse
stays separate and resource-free. Receipt absence is never inferred from an
unchanged file or lack of observed effect.

A compatible direct blocked model leaf may receive explicit NEW operator
authority. One Session transaction retains its old checkpoint/intent/key only in
private conversation audit, records exactly aborted/operator_retry publicly,
admits a fresh owned child and replaces only its matching saved slot/tools/on.
The fresh task prepares its own arguments/key through ordinary acknowledged
execution. Prior outputs/receipts/usage remain unchanged; durable nonce winners
deduplicate lost ACK/reopen, and real invocation/finalizer/abort/close guards stay
in force. Original offered/current callable declaration and stored/current
implementation/schema/workspace/replay must fit before admission; no policy-name
heuristic or mutable reload registry is added. A final terminate hold that a
pipy before DE25b stored is reported and cannot be resolved away. DE13/14/15/
24/25/30 and DE15/28 full exposed graph obligations remain.


## DE13a normal rich-value prerequisite

Normal tool results now retain [arbitrary finite details and explicit
presence](tool-details.md), including scalar/array/null, through the actual
executor, canonical receipt/history, completed view and SDK/CLI. Old v1 arenas
and unknown None presence are preserved. No tool task/receipt ownership, replay,
unsafe block, control or settlement policy changes. The outer ordinary fact/
receipt remains v1 with independently versioned canonical content. Parent DE13
unsafe interrupted-error continuation remains OPEN; retained reporting and ordinary
failures are implemented separately by DE13b below.

## Retained reporting and ordinary tool failures (DE13b)

An executing durable tool receives `DurableToolContext`. Its
`report_details(value)` replaces retained details and returns only after that
prefix has committed successfully. It raises a fixed refusal if admission or
persistence authority is lost. `NO_TOOL_DETAILS` explicitly clears the value;
`None`, false, zero, empty containers and scalar/array/object values remain
present. A final result inherits retained details only when its own details are
exactly absent. Explicit final null, empty values and legacy unknown presence
are not replaced. Since P16 slice S1 the shared executor offers the same
`report_details`, `report_diagnostic` and `retained_output()` on every
`ToolContext`, without committing, and a tool may omit its output
(`RETAINED_OUTPUT`) in either host; see [tool details](tool-details.md#omitted-output-and-reported-progress-p16).

`report_diagnostic(severity=..., message=..., code=None)` accepts the finite
severities `info`, `warning` and `error`. Diagnostics must fit the reserved model
text space and be UTF-8 representable before admission. Diagnostics and the
ordinary output callback are void: normal return is **not** a persistence ACK.
Ordinary callback failures, including a failed error-path wake, cannot escape
into the Bash selector. Infrastructure failure takes precedence over a handled
tool error. A previously admitted epoch remains owned after a later refusal;
there is no rollback fiction or acknowledgement after an uncertain commit.

One host-owned flusher commits the current `pi.tool.progress` document on the
existing Session transaction line. Both Bash capture and extension partial
normalization enter retained admission before copying/converting their payload.
The existing native worker, admitted callbacks, barrier waiters, commit task,
flusher and physical finalizers remain joined before the store lease releases.
A commit task retains its payload until a successful document update transfers
ownership to the transaction; only backend completion and adoption permit ACK.
Metadata guards protect admission/epochs and never run foreign-reference
cleanup, payload copying or storage I/O. One nonblocking preparation workspace
bounds allocating work; a busy workspace refuses immediately. Up to 16 callback
or explicit-barrier lifetimes may remain admitted, with waiting barriers holding
only their prefix/permit rather than earlier payload copies.

Current progress policy is provisional native policy, not Pi timing parity:

| Item | Current policy |
| --- | --- |
| Whole progress snapshot | 512 KiB compact escaped JSON and 32,768 logical nodes |
| Retained output | Last 50 KiB UTF-8 / 2,000 lines, with dropped counters |
| Periodic writes | At least 200 ms apart and a 128 KiB/s token budget with one snapshot burst |
| Explicit details barrier/final drain | Flush required prefix without periodic throttling |
| Diagnostic text | Reserved within the existing 64 Ki-character model result limit |

Capture checks capacity before expanding containers or encoding large scalars.
The strict plain finite JSON/binary64 domain remains unchanged; historical
canonical values retain their unrestricted depth/value contract. Extension
forwarding first performs bounded normal-value capture, then the existing JSON
text normalization; ordinary producer and forwarding policies are unchanged.
Each changed progress commit uses the existing always-base checkpoint policy,
so repeated flushes retain one current base. This does not bound SQLite WAL,
whole conversation/request history, graph scans, database amplification or RSS.
The finite worst-state resource controls account for native payload/index/
encoder/decoder ownership, transaction/cache overlap and scalar workspaces;
they do not establish those broader budgets. Pi's 100 ms / 100 KiB/s behavior
and full DE26/33/27/28 obligations remain open.

A real ordinary invoke exception, invalid final result or refused progress now
produces a fixed `tool_error` category on the same raw **failed** child and a
model-visible error result. Categories are `invocation_exception`,
`invalid_result`, `invalid_progress` and `progress_capacity`; exception wording
never determines them and private exception text is not projected. A returned
ordinary `is_error` result remains a completed tool execution. Valid completed
and failed results continue the actual next provider request once, with existing
ordered slots and usage settlement. Lost Session/commit/callback infrastructure
authority does not create a handled failure result.

A partial result (an extension tool's `ctx.on_update`, MCP progress) replaces
the one before it, so one that cannot be taken never fails the call: past the
snapshot capacity, not storable, or sent while another thread's is being
taken, it is dropped and the tool's result stands. `on_update` with something
else than a `ToolResult` raises `TypeError` in the tool, as in the ordinary
loop.

An intentional `ToolArgumentError` raised inside a tool invocation retains the
shared executor's argument-refusal behavior: the tool's useful message and
`malformed_arguments=True` remain a normal completed outcome. For example,
`find` with an empty pattern preserves its semantic argument error. Without
diagnostics this uses fact/receipt v1. Other `ValueError` or ordinary exceptions
from invocation still use the fixed `invocation_exception` failed outcome.

Request admission, tool-call admission and explicit operator retry compare full
supported model declarations in the canonical decoder's schema-list form. A
schema array and its frozen request tuple therefore agree, including `required`
and nested `enum` arrays. Names, descriptions, schema modes, schema contents and
catalog order remain strict; unsupported metadata and live hooks are rejected
before normalization. Saved declarations and private implementation, revision,
replay, workspace and receipt authority keep their existing checks and bytes.

Unchanged normal outputs retain outer fact/receipt v1. Diagnostics or a handled
failure use closed fact/receipt v2. On settlement, one internal
`Entry.data.nativeToolReceipt` carries the exact saved, validated receipt2 read
on that transaction line; its nested full fact is the only outcome authority.
Task documents retire normally. All later readers validate the carrier, full
fact, exact canonical projection, parent/conversation/call/task/slot ownership
and permitted terminal cause. Non-object task result references and missing,
non-integer or out-of-range entry IDs use fixed validation refusals. Candidate
lookup accepts only exact integer keys before the shared result predicate runs;
completing children retain their existing safe-skip behavior. Malformed references
cannot escape as incidental attribute, key or unhashable-key errors.
Private intent, prepared arguments, workspace and
idempotency key remain internal: metadata inspection, completed output, CLI JSON
and provider wire do not export the carrier. The public full fact retains raw
supported content; the model projection bounds text, preserves image order and
keeps empty text blocks when they represent retained newline separators.

Since P15 slice S3 of the [loop integration design](durable-loop-integration-design.md)
native tool results accept signed text blocks (Pi `textSignature`), as Pi's do.
A result keeps its blocks when they carry more than its text: an image or a
signature. The canonical codec stores the signature in the existing `blocks`
schema, and the model projection keeps it on a bounded text slice, as Pi's
`boundContent` spreads the item; the `<harness>` suffix block is never signed.
Provider adapters send no tool-result text signature, as Pi's do. Slice S4
pairs this with Pi in `retained-tool-reporting-v1` (below), which closes
`pipy-durable-p15-tool-text-signatures`; plan row P15 itself stays with
DE06–08, DE24 and DE33.

The cumulative `retained-tool-reporting-v1` comparison follows the existing
22 phases with six actual public Harness/native cases: reported details with
absent final details, explicit final null, failure after reported details,
failure without details, since P16 slice S2 an omitted output whose 2100
lines exceed the 2000-line window, and since P15 slice S4 an image with a signed
text above the bound. It retains raw records, committed prefix
ACKs, model requests and fake-provider wire bodies, and checks the actual next
answer and reopen without another effect. Only its declared common observables
are paired. Both normal fixtures omit their final output (`RETAINED_OUTPUT` on
the native side), so the output text of the normal cases is paired, and the
truncation case pairs the `truncated` diagnostic's code, its dropped lines, the
diagnostic order and the kept lines. Since DE33f the native fixture declares Pi's output
limits (`OutputLimits(pi=True)`, [output windows](durable-coding-tools.md#output-windows-de33f)),
so both windows keep the beginning and drop 200 bytes, and the whole text
and diagnostic are paired; before, native's window kept the end, a declared
raw difference that DE33f removed. With
this pairing and the ordinary-host cases of S1,
`pipy-durable-p16-omitted-tool-output` is closed. A sixth case (P15 slice S4)
returns an image and a signed text of 2100 lines: both sides keep the image,
the signature on the bounded text block and an unsigned harness block, send the
same content in the next request without the signature on the wire, and keep
the signature after reopen; Pi's 1.5.0 `boundContent` spread is re-confirmed
there. Since DE33f both sides bound it with the `truncated` diagnostic
(native tools without Pi's limits keep `[tool output truncated]`). Native
ordinary failures
do use their retained output. Pi's automatic error diagnostic and native's fixed
recovery category/model suffix, warning spelling and reporting stage, graph
shape and policy constants remain raw differences. The comparison does not
measure timing/capacity or establish whole-feature parity.

DE13b did not produce or accept an interrupted branch as a failed-child
continuation cause. C1 adds the bounded recovered-execute case below; explicit
old-blocked upgrades remain C2 and operational replay ceilings remain DE14;
provider retry/auth/default activation and general graph work keep their existing
owners. Parent DE13 and all 43 whole parity obligations remain open.


## Interrupted recovered execute continuation (DE13c1)

An intact, model-owned recovered execute intent can settle without another tool
invocation. The existing committed receipt wins first. If none exists, an unsafe
intent, or one whose current implementation is missing or changed, produces an
`interrupted` fact2/receipt2 with the actual retained output, details presence and
diagnostics. Its child is raw FAILED; model text appends `Tool execution
interrupted; result is uncertain.` in the existing harness wrapper. This is an
uncertain observation, not success or proof that no effect occurred. Exact
saved-safe/current-safe replay retains the saved arguments/key and its existing
compatibility checks; public replay additionally requires the whole catalog to
be unchanged.

The interrupted cause contains exactly `reason`, `attempts` and `restarts`.
`reason` is `interrupted`, or `restart_limit` when the restart limit ended the
call; a restart-limit cause always has a positive restart count.
Unknown counters are explicit null, never omitted or invented zero. Attempts
come from validated committed progress. Restarts describe the current task's
checkpoint-local scheduler observation, not a cumulative total. Receipt-absent
execute rejects an invalid present restart source before public scheduler writes
and revalidates it at the receipt transaction. A valid saved receipt settles with
its own counters unchanged; subsequent restart metadata cannot replace that
first winner, and the restart limit settles it unchanged too. Without such a
receipt, a call cut off the [restart limit](durable-restart-parking.md#built-in-restart-limit-endings-r15-2b)
times in a row is not run again, safe replay included: it ends in this receipt2
form with the `restart_limit` cause, its model text closes with `Tool execution
was interrupted N times in a row; it is not run again.`, and its raw FAILED
error carries detail `{"reason": "restart_limit"}`. No operation resets the
current budget observation (bridge slice R15-2a removed same-task reset), so a
newly created receipt records the current streak, or null when the task has
none, never an invented zero. Invalid or opaque receipt/progress authority never
permits synthesis. Missing historical progress yields absent details and empty
output.

Public resume admits changed or missing tools only for a closed noninvoking
recovery: every unresolved child must be an eligible execute requiring no replay
or supported receipt settlement, or a call that the owner's restart limit ends
without running it again, a pre-intent one included. Otherwise a pre-intent
child, old provider request or any required safe replay refuses before
scheduler/task/entry/header writes, even if only an unrelated tool disappeared. Restoring the original catalog remains a
control. The next request retains saved members in saved order intersected with
unchanged supported current capabilities. New capabilities never enlarge saved
authority. Normal same-catalog requests are not rebuilt by this binding. The
original header and provider/material/transport guards remain unchanged.

Automatic resume keeps every historical blocked origin held, including uncertain, incompatible,
invalid_result and intent-less forms. Any receipt on blocked work is an opaque
repair fence. Existing explicit new-key authorization keeps its guards. C2 owns
historical migration, including an older B runtime reading a C1 receipt on a
store originally admitted by B and writing blocked/intent-None. C1 preserves
that receipt and hold. Identified admissions use the DE18b header and require
a reader that understands run membership. No reason label
alone distinguishes ordinary failure from reporting infrastructure loss after an
effect. The [C1 contract](specs/2026-10-27-de13c1-interrupted-continuation-plan.md)
requires real cold SDK/CLI cuts, receipt-first-winner and all-reader proofs.
DE13/P21, C2, DE14, P15/P16 and the broader durable parity obligations remain open.


## Explicit historical adjudication (DE13c2)

The [separate operator operation](durable-adjudication.md) validates a blocked
model-owned attempt and either preserves the actual supported receipt or uses
its intact saved intent to commit the existing C1 uncertain interrupted form.
No invocation, preparation, new task or model entry occurs in operator code.
Existing settlement remains the sole result producer. Opaque/newer receipts and
intent-less absent/default evidence remain held; no reason label proves origin.
Valid receipts take priority over irrelevant current progress/restart metadata.
The native-only audit protocol is not claimed as a Pi API equivalent.

## Closing a running POSIX bash tool (DE16i)

Closing a durable product session signals the running tool. The native bash
adapter sends SIGKILL to its command's process group and waits for its direct
shell child. An output read or reporting exception also runs this cleanup.
The durable executor joins the worker through its finalizer before releasing
the SQLite lease. A custom executor that ignores cancellation holds close and
the lease until it returns.

On macOS and Linux, every writable SQLite opener using this protocol must
acquire both the existing `<database>.lock` and a persistent, private
`<database>-wal-shm` before connecting. The second file is the bash guard.
Its double suffix uses names already reserved by DE03. Only the model-visible
durable bash shell inherits the read-only guard descriptor. Launch records
stay in the host's separate `<database>.lock` file. A descendant can retain
its guard across fork, exec and a change of process group or session. The host
closes its copy on store close. The kernel releases the guard after the last
copy closes. Keep both sidecars in place.

**A background job of a completed call does not lock the session.** When every
launch the last owner recorded has completed, only a job such a call left
running (a dev server, say) can hold the guard. Print, JSON, RPC, terminal and
SDK product sessions, session changes and `pipy durable start|resume|tui` in
text output then open the store and write one line to their diagnostics (an SDK
session needs a `diagnostic_sink` for that):

```text
pipy: A background process of an earlier bash call in this session is still running and can still change files (process group 4711).
```

The number is missing when the job left its process group; other calls' groups
that still exist are listed too. The open leaves the old guard file to the job
and locks a new one under the same name, so the line comes once, not at every
open while the job runs. An opener that has nobody to warn refuses as below:
`pipy durable inspect`, `pipy durable rpc`, `--format json`, the durable SDK's
own openers, and renaming, deleting or migrating a session.

The guard stays when any recorded launch has no completion, or its record is
damaged or from a pipy version before this rule. A call has none after a host death, and also when it only returned
because the session was closing: such a call settles as interrupted, and what
it left running may still write.

A host SIGKILL skips live cleanup. While a descendant holds the guard, every
other writable open reports `store_guard_held`. A normal shell exit can also
leave a background job running: the call settles once the shell has exited
and the output has been silent for 100 ms (Pi `waitForChildProcess`), even
if the job still holds the output open. Without a redirect the job loses its
output then. The diagnostic lists
invocations without a recorded completion first, then up to the five most
recent completed launches, newest first. It reports the number omitted as
`and K more`. The 4096-byte limit also applies when incomplete calls alone
fill the message. Each entry gives the ID, UTC launch time, initial shell PID
and PGID, and kernel process start time (Mach absolute time on macOS, clock
ticks since boot on Linux). The next owner clears the records in the owner
lock after acquiring both locks. A completed invocation points to a possible
surviving background job. An invocation with no recorded completion may have been
cut off by a close or by host death. Missing details appear as `unknown`.

These records can be stale. Wait for the job to finish, or independently
identify it before stopping it, then retry the writable open. An idle holder
can delay takeover indefinitely. Right after live close, an in-group child
may still be releasing its copy. The process tests retry only guard contention
for up to 15 seconds.

**Documented limit, shared with Pi 1.5.0.** An old writer can act before
takeover. A descendant that closes or unlocks its guard can also act after
takeover, while the next owner holds the store. Pi has no store guard, spawns
bash detached and runs no cleanup on host death, so any surviving descendant
can act. Both resumptions of an interrupted unsafe call retain the same
uncertain receipt and a single invocation.
`test_bash_writer_dropping_guard_acts_after_takeover_and_stays_uncertain`
pins this: the shell closes its guard, the host dies, the first reopen
succeeds and the old writer writes its marker afterwards. Stronger containment
requires an execution boundary that covers every writer.
[Host-death design](specs/2026-11-30-durable-host-death-containment.md) ·
[DE16/P10 checklist](specs/2026-11-30-durable-de16-remainder-slices.md#de16p10-acceptance-checklist-2026-12-01)

### Reproduce the comparison

Use the pinned snapshot from the [durable reference runner](durable-reference.md).
The development Pi checkout used for this comparison was at `11296003c`.
The runner exported literal `v1.5.0` (`f9a26365`) from its Git objects and
verified Node 26.13.0 and npm 11.20.0. With that Node on PATH and a fresh
absolute scratch directory in `$scratch`, run the following from the repo root.

```sh
uv run python scripts/durable_pi_comparison.py reference \
  --pi-source "${PI_MONO_DIR:-$HOME/src/pi-mono}" --output "$scratch/reference"
uv run pytest tests/durable/test_product_process.py -k bash --basetemp="$scratch/native"
native=$(find "$scratch/native" -name bash-close.json -exec grep -l '"stream_fault": false' {} \;)
cp scripts/durable_reference/cases/bash-close.mts "$scratch/reference/snapshot/"
(cd "$scratch/reference/snapshot" && node \
  --import ./packages/coding-agent/src/experimental/source-resolver.ts bash-close.mts "$native") \
  > "$scratch/pi-close.json"
```

Pi's signal-ignoring tool in `harness-lifecycle` deliberately holds its
handler open. Both traces observe handler entry, close signal, storage held
during cleanup, handler exit and storage release, in that order. Pi probes
MemoryStorage. Native uses independent SQLite openers and records the result
in `bash-close.json` under each close case. Its pipe gate and direct-parent
wait establish that the grandchild lost the ability to write and the shell
was reaped. The host-death cut records the guard refusal followed by a gated write in
`bash-crash.json`. The detached control drops the guard and writes after takeover.
`bash-drop-takeover.json` records the running shell that drops its guard,
the first-attempt takeover and the marker written under the new owner. Neither cut races an admitted commit. Bridge D1's
single-batch scheduling stays in effect. Every DE16/P10 condition holds on 2026-12-09.

## Pi durable's coding tools (DE33)

Pi's opt-in `coding-tools` extension (`read`, `write`, `edit`, `bash`,
`powershell`) is ported slice by slice in `durable/coding_tools`; the
built-in catalog above keeps the native tools. DE33a adds the image rules
of `read` and the optional Pillow processor, DE33b the edit core (Pi's
argument repair, the unified patch in `edit`'s details, the result shapes),
DE33c the `read` tool on the call's environment, DE33d `write` and `edit`,
DE33e `bash` and `powershell`, DE33f Pi's output windows. DE33g makes them
installable: `create_coding_tools(images=None)` is the `coding-tools`
extension of registry tools (`pi.coding.<tool>`, declaration-digest
revisions, `unsafe`) for an agent registry or a product catalog, and phase
`coding-tools-v1` compares them with Pi's; see
[durable coding tools](durable-coding-tools.md#installing-the-coding-tools-de33g)
and the [work order](specs/2026-12-08-durable-de33-slices.md).

## Tool search ranking (DE34a)

`durable.search` is Pi's `search.ts` (now `ranking.ts` of pi-codemode), the ranking that Pi's
`tool_search` tool and code mode's `searchTools()` share (bridge U54).
`rank_documents(query, documents, limit)` takes `SearchDocument(name,
text, namespace_text)` values and returns the names of the best matches:

- Okapi BM25 (k1 1.2, b 0.75) over `text`, with the name and the namespace
  text as fields of their own: a query term in the name weighs three IDFs,
  in the namespace text half of one; only `text` is length-normalized.
- A query that is a tool's name, or its name after a `__` (`thread_read`,
  `dev-app__thread_read`), ranks that tool first; then a tool matching more
  query terms ranks above one matching fewer; then the score. A tool whose
  whole local name (after the last `__`) is in the query gets a bonus of
  every query term's IDF. Ties keep document order.
- `tokenize` normalizes to NFC, splits camelCase, keeps letters, marks and
  numbers of every script, drops English stop words and folds English
  plurals.

Pi segments text with `Intl.Segmenter`, whose ICU dictionaries split
Chinese, Japanese and Thai into words. Python has none, so text in scripts
written without spaces (Han, Hiragana, Katakana, Thai, Lao, Khmer,
Myanmar) becomes overlapping character bigrams, except that a run of
Katakana stays one word, also next to Han or Hiragana, and a
prolonged-sound or iteration mark (`ー`, `ｰ`, `ヽ`, `ヾ`) after Hiragana or
Han stays in that run (`すごーい` has no lone `ー` term). Every other text
gives Pi's terms, and a query word in such
a script still finds a document that contains it. A one-character term of
such a script inside a longer run finds nothing. The values are pinned
against a capture of Pi's module
(`tests/fixtures/durable/tool-search-rank-v1.expected.json`, made with
`scripts/durable_reference/search_capture.mts` over `search_cases.py`).
The ordinary loop's `tool_search` keeps the coding agent's ranker
(`native/tool_search.py`). The durable `tool_search` tool (DE34b, below)
uses `durable.search`; DE34c code mode discovery will; see the
[work order](specs/2026-12-08-durable-de34-slices.md).

## The `tool_search` tool (DE34b)

`durable.tool_search` is Pi durable 1.5.0's `tool-search.ts`. The
`tool-search` extension (`tool_search_extension()`) offers one tool,
`tool_search`: model-only (`callers=("model",)`, so other tools and
scripts cannot call it), replay-safe, with Pi's fixed description and
open schema (`query`, optional `limit`, default 8; held as a foreign
schema because `limit` is a JSON `number`). A call ranks the agent's
deferred tools (`api.agent().deferred`, the agent the tool phase resolved:
tools the model may call that it is not offered yet) by their search text
(description, then parameter names and descriptions) and answers:

- `Loaded N tool(s). They are available from your next call:` with one
  `- name: first line of its description` per match, `details.loaded`
  the names, and `add_tools` the names, so the round's settlement appends
  them to the conversation's `modelTools` (`add`, or the explicit list)
  and the next request appends their declarations without removing any
  (the cached prefix holds). Loaded tools stay per fork branch, after a
  reset and after a reopen.
- `No matching tools found.` with `details.loaded == []`, loading
  nothing.
- An error result for an empty query or a limit that is not a positive
  integer (`<harness>` block with `query must not be empty` /
  `limit must be a positive integer`), loading nothing. Pi throws there
  and ends the task `failed`; native returns the error (decision 11).

A rerun after a restart searches again on its own phase and loads by
name, so the tools are loaded once. `DurableToolContext.api.agent()` gives
any durable tool the phase's agent (Pi `api.agent`). Nothing installs the
extension by default; a host installs it in its agent source's registry
and its seed must authorize `tool_search` and the deferred tools. The
durable hosts install it when they have deferred tools (DE34d, see
[host wiring](#host-wiring-de24e2c)).

## Code mode discovery values (DE34c)

`durable.codemode_discovery` holds what a durable code mode call knows
about the tools its script may call, as values: Pi durable 1.5.0's
`codemode/describe.ts` and the discovery part of `codemode/codemode.ts`.
Pipy's code mode runs Python, so the values are Pi's in Python spelling.
The durable codemode tool (DE35b, below) stores the record in its start.

- `CodemodeNamespace(name, prefix, description, instructions)` groups tools
  by name prefix, such as an MCP server's `mcp__github__`;
  `namespace_of(name, namespaces)` picks the longest prefix the name starts
  with.
- `declaration_of(tool)` and `sample_of(tool)`: a tool's description and
  declaration, rendered by `codemode/declarations.py`
  (`tools.read(args: {...}) -> str`; a tool without an output schema
  resolves to its text).
- `section_tools(agent.callable)` leaves out deferred tools and code
  mode's internal tools; the prompt section is built from the rest
  ([below](#code-mode-api-pi-19)).
- `discovery_record(agent.callable, namespaces)` is the start record a
  codemode call stores once, before its script runs: every callable tool
  (deferred ones included) with `name`, `jsName` (its identifier), its
  sample as `description`, `structured` when it declares an output schema
  and `hidden` for code mode's internal tools (`pi_codemode__` names), and
  the namespaces of the tools that are not hidden. It is a plain
  canonical-codec value with Pi's field names.
- `discover(record, helper, arguments)` answers `search_tools(query,
  limit=8, namespace=None)`, `describe_tool(name)` and
  `describe_namespace(name)` from the record alone, ranking with
  `durable.search` over each tool's sample and its namespace's name,
  description and instructions. What Pi's discovery throws (a query that
  is not a string, a limit that is not a positive integer, a namespace
  that is not a string, an unknown helper) raises `DiscoveryError` with
  the message the script sees. `all_tools(record)` is `ALL_TOOLS`, and
  `script_tools(record)` the tools a script calls.

Hidden tools never reach `ALL_TOOLS`, `script_tools`, search, describe or
a namespace. Because every answer comes from the stored record, a call
that reruns after a restart answers what its first run answered, even
when tools were removed, added or redeclared or a namespace changed in
between; a cut before the record's commit records the registry the rerun
sees. Tests pin both on Memory and SQLite (a real SIGKILL right after the
commit) with a model-only fixture tool that stands in for DE35's codemode
tool: its call reads `api.agent().callable` and stores the record in its
`pi.tool` task's document with `api.commit`. The ordinary loop's code mode
discovery (`coding/codemode_discovery.py`) is unchanged. Declared
differences from Pi (DE34e): Python declarations instead of TypeScript,
Python identifiers (a keyword gets a trailing `_`), snake_case helper
names, and the internal prefix `pi_codemode__` instead of `pi.codemode.`;
see the
[work order](specs/2026-12-08-durable-de34-slices.md#de34c-decisions-2026-12-08).

## Code mode `api()` (Pi 1.9)

A durable session no longer puts the declarations of all tools into the
prompt. The model learns names, and a script asks for the rest:

```python
text(api("github"))                                  # a namespace
text(api("read", "github.get_me"))                   # tools by name
text(api({"query": "open issues", "namespace": "github"}))  # a search
```

- **A namespace** is shown with one signature per tool, or as an index of its
  tool names when it is large.
- **A tool by name** is shown with its whole documentation. Any spelling
  works: `github`, `mcp__github__get_me`, `github.get_me`, or `get_me` alone.
  A spelling that fits several tools shows them all.
- **A search** ranks as `search_tools` does and shows the hits.
- Several arguments can be mixed in one call. "…" marks text cut short.

`api()` also finds deferred tools. It answers for the tools the call's agent
can run, without those the answered request withheld. The answer is journaled
like that of any host function, so a rerun after a restart hands the script the
same text. `search_tools`, `describe_tool`, `describe_namespace` and `ALL_TOOLS`
stay and answer from the start record.

The `codemode` prompt section (`codemode_section` in
`durable.codemode_api`) is short:

- one line for the tools the model is offered anyway, and only when some of
  them do not return their text to a script;
- the names of the other tools without a namespace;
- one line for each namespace, in JavaScript's `localeCompare` order. Long
  descriptions shrink together; a name is never dropped.

Whole declarations follow only as far as
[`codemode.inlineBudget`](settings.md#tools) allows. Its default in a durable
session is `0`. Every group places its cheapest tool before any group places
its next. Under `codemode.mode: "only"` the hidden `direct` tools are always
declared, because the model sees them nowhere else.

Scripts may write a tool's name in any case and punctuation, in durable and
ordinary sessions: `tools.Bash` calls `bash`. A namespace can be written as a
member: `tools.mcp__github.get_me` and `tools.mcp.github.get_me` call
`mcp__github__get_me`. An exact name always wins; a spelling that fits several
tools is an error that lists them.

Different from Pi: declarations are Python; a namespace is a group of tools
with a common name prefix, as MCP servers have, and an extension cannot declare
one of its own. The ordinary loop keeps its tool description with declarations
([code mode](codemode.md#what-the-model-is-told)).

Tests: `tests/durable/test_codemode_api.py`,
`tests/durable/test_de45d_codemode_describe.py`, and in
`tests/durable/test_durable_codemode_tool.py` a script killed after `api()`
answered.

## The durable codemode tool (DE35b)

`durable.codemode_tool` is the first attempt of Pi durable 1.5.0's
`codemode` tool (`codemode/codemode.ts`); `codemode_extension(options)`
offers it with the `codemode` section. The model writes a Python script,
optionally after Pi's options line
(`// @options: {"max_output_tokens": ..., "timeout_ms": ...}`); the
script calls the conversation's callable tools as `tools.<name>(args)` and
the discovery helpers. The tool is model-only (`callers=("model",)`) and
replay-safe. The durable hosts install it since DE38c1
([below](#durable-code-mode-in-the-hosts-de38c1)); the modules import no
`wasmtime` (a runtime that fails after the host's probe gives the
sandbox's failure as the script's result). `CodemodeToolOptions` take the
namespaces, the section's token budget, the runtime paths, the limits and
the host's declared globals ([below](#declared-host-globals-de38a1)).

A call runs the script deterministically (DE35a) and keeps two documents
in its `pi.tool` task, which retire with it (`durable.codemode_docs`):

- **`pi.codemode.run`.** The call's first commit pins `start`: the module
  version (`CODEMODE_MODULE_VERSION = 3` since DE38a1), `startedAt` (the call's clock,
  whole ms), a 32-bit `seed`, the effective `deadline` (`startedAt` plus
  `timeout_ms` when set, else plus the configured `wall_seconds`, else
  `null` for no time limit, DE36a), the DE34c discovery record's `tools`
  and `namespaces`, the globals (each discovery helper's `{name}`, then
  the three `models` reads' `{name, spread}` when the tool has a catalog,
  DE38a2, then each declared host global's `{name, spread}`, DE38a1),
  `maxOutputTokens`, the script `limits`
  (every `ScriptLimits` field but `wall_seconds`, DE36a) and `store` (the
  durable store's values as that commit read them, DE37a, below). The worker starts from exactly that
  record, and the sandbox's fingerprint is committed into it before any
  call is launched. `result` is the outcome the call decided, stored once,
  with its `details.calls` (DE37b, below) and a successful script's store
  writes as `pendingWrites` (DE37a); `outputDir` is the directory of the
  call's output files, recorded before the first one is written (DE37c,
  [below](#the-durable-codemode-result-de37c)).
- **`pi.codemode.journal`.** One entry per delivered result, in delivery
  order: the call `id`, the clock value `at`, `issuedAfter` (the calls the
  script had made after processing it, once acknowledged) and, for a
  global, its name, arguments (a discovery helper's object, a declared
  global's positional list, none when they are not durable JSON) and
  outcome, and for a tool call
  refused by its arguments alone, `refusal`: the tool's name and the text
  the script got (DE36a); `firstIssued` is the
  count after the script's first run. A tool call's result is its nested
  call's, keyed `c<id>` (`DurableNestedCalls.execute(..., key=...)`).

`durable.codemode_journal` drives it: finished calls and acknowledged
counts go into one journal commit, one in flight at a time; a result is
delivered only after its commit; a call launches only once the count of
the drain that made it is committed, so every key an attempt admitted is
at most its last recorded count. A rerun returns a stored outcome without
a worker; another module version, a start without pinned limits or a
passed deadline ends the call with a stored error. A rerun with journal
entries replays them (DE36a, [recovery](#codemode-recovery-guide-de36d));
once it caught up, or at a first run's acknowledgement without entries, it
checks the calls it holds against those an earlier attempt admitted and
goes on live (DE36b). Every outcome an
attempt stores ends the call's live nested calls in the same commit
(DE36a2, [the attempt's end](#codemode-recovery-guide-de36d)).
A script that waits only for nested calls that sleep stops, and the call
waits for them without a worker ([below](#a-script-that-sleeps-pi-111)).
The result's layout, output files and images are DE37c's, its result
mapping and `details.calls` DE37b's (both below).
Tests: `tests/durable/test_durable_codemode_tool.py` (Memory, SQLite,
reopen, SIGKILL before the first admission, after an admission before its
result's journal commit, after a journal commit before its delivery, after
a delivery before the next count commit, after the outcome). See the
[work order](specs/2026-12-08-durable-de35-slices.md#de35b-decisions-2026-12-08).

### A script that sleeps (Pi 1.11)

A script can wait for hours for a call that sleeps: one a `beforeTool` hook
[holds for an answer](durable-hooks.md#holding-a-call-for-an-answer-pi-16), or
one whose tool returned a [`ToolPark`](#tools-that-sleep-pi-16). It does not
hold a worker meanwhile. The call parks when all of this holds:

- the script waits, and has made at least one call,
- every call it is still waiting for is a nested tool call that sleeps or waits
  itself; one that runs, or a global such as `models.classify`, keeps the
  worker,
- every result it got before is in the journal.

The worker then stops, the call stores no result and shows `waiting`, and the
Session can go idle. The first of the calls that ends wakes it. The script runs
again from the journal, as after a restart, gets what ended meanwhile in the
order it ended, and goes on or parks again. That is no restart: nothing counts
against the restart limit, and no call that ended runs again.

`timeout_ms` stays the deadline it was, sleep included. When it passes while the
script sleeps, the call ends with the same message as a running script's, lists
its calls, and starts no worker for it. The sleeping calls are aborted, and so
are calls a script leaves behind asleep; their tools' `cancel` runs. In the
result's call rows an ended call's time is its whole span, sleep included; a
call without a result has none.

Different from Pi: Pi wakes the script at its deadline with a task of its own
(`pi.codemode.deadline`). Here the wait itself has a deadline (`until` in the
task's `waiting` state), which only code mode sets, so there is no other task to
see or to disarm. A pipy older than this one cannot open a store whose script
waits with a deadline. Tests: `tests/durable/test_codemode_park.py`.

### Tools that arrive later (Pi 1.10)

A script can call a tool that is not there yet, for example of a server that is
still connecting. The extension names the namespace, the tool's name prefix
without `__`:

```python
registry.install(Extension("docs", pending_namespaces=("docs",)))
# later, with its tools; no longer pending
registry.install(Extension("docs", tools=(search,)))
```

- **What the model sees.** The prompt section and `api()` list the namespace as
  "connecting: its tools are not listed yet; a call to one by name waits for
  it", until its first tool is there. A search names the namespaces it could not
  search. A `CodemodeNamespace` with the prefix adds a description; without one
  the namespace is listed under its own name.
- **The call.** `tools.docs.search({...})` in any spelling makes the call, with
  the namespace in its input. The call sleeps until a tool fits the name; hooks
  and results then see that tool's name. Every change of the registry wakes it.
  The script waits like for [any sleeping call](#a-script-that-sleeps-pi-111).
- **When no tool comes.** The call fails with a `ToolError` that says why: the
  namespace arrived without tools, it has no such tool (with up to ten names it
  has), or it is still connecting after a minute.
- **Fixed at the start.** A script keeps the pending namespaces it started with,
  also when it runs again. The discovery helpers and `ALL_TOOLS` do not list
  late tools.

Different from Pi: `pending` belongs to the extension and not to a namespace
object, because pipy groups tools by name prefix. The name of the found tool is
kept in the call's stored intent (`tool`), not beside it. pipy's own MCP servers do not
use this: a session has all their tools when it opens. Tests:
`tests/durable/test_codemode_pending.py`.

## Declared host globals (DE38a1)

A host gives durable scripts functions of its own as globals (Pi's
internal `CodemodeToolOptions.globals`): `CodemodeToolOptions(globals=
(CodemodeGlobal("next", execute), CodemodeGlobal("lookup.all", execute,
spread=True)))` (`codemode/host_globals.py`). The script calls them as
`next()` or `lookup.all(1, "x")`, blocking or with `.submit(...)`, in the
tool calls' id sequence; keyword arguments raise `TypeError`, an error
raises `ValueError`.

- **Declarations.** A name is a function or one namespace plus member,
  ASCII identifiers; keywords, names starting with `_`, the prelude's
  bindings and `models` are refused, as are duplicates and a function
  that is also a namespace, when the tool is made (`ValueError`). A Python
  built-in such as `next` may be declared and shadows it in the script
  only.
- **Arguments.** A spread global sends every positional argument, any
  other its first one; both are journaled as the positional list, so an
  omitted argument (`[]`), `None` (`[null]`) and arguments that are not
  durable JSON (no `args`, the call raises) stay apart. The executor,
  `execute(args, call)`, gets a spread global's list, else the first
  argument or `NO_ARGUMENT`.
- **Journal and replay.** The start pins each declaration
  (`{name, spread}`), never the executor. A live call runs the host's
  executor on a thread and journals name, arguments and outcome before
  the script sees the answer; a replay answers a journaled call from the
  journal and calls no executor; a new call after the catch-up runs the
  executor the host has now, or answers `Unknown global <name>` when it
  has none. A changed historical name or argument diverges before any new
  effect (DE36).
- **What an executor may do.** An executor killed before its journal
  commit runs again on the rerun, and the script sees only that answer.
  It is therefore a journaled read or an idempotent host action; it gets
  no durable API, and irreversible work belongs in a tool. `call.cancel`
  is set when the answer has nowhere to go (script ended, call stopped,
  divergence): an executor that ends after it answers nothing and leaves
  no entry, and one not admitted before the call stopped is never started
  (one admitted just before may start with `cancel` already set).
  Any exception an executor raises, a cancellation of its own included,
  is the script's error, with its text or `<name>() failed`. The attempt's end waits for running executors,
  so one must honour `cancel`.

Starts of module version 2 or earlier get the version refusal before any
executor runs. Tests: `tests/test_native_codemode_host_globals.py`
(guest) and `tests/durable/test_durable_codemode_globals.py` (Memory,
SQLite, SIGKILL between a global's journal commit and its delivery and
inside an executor, reopened SQLite). See the
[work order](specs/2026-12-09-durable-de38-slices.md#de38a1-decisions-2026-12-11).

## Model catalog reads (DE38a2)

With a typed model catalog (`CodemodeToolOptions(models=TypedModelCatalog(
catalog_state))`, `catalog_types.py`) a durable script reads Pi's model
catalog (Pi durable `codemode/models.ts`, `CATALOG_GLOBALS`):

```python
models.get_models_of_type("classifier")          # every classifier row
models.get_available_of_type("chat", "openrouter")  # configured auth only
models.get_model_of_type("image", "openrouter", "some/model")  # or None
```

- **Types and rows.** `type` is `"chat"`, `"image"` or `"classifier"`.
  Chat rows are the merged catalog's rows (built-in, `models.json`,
  extension providers); image-generation and classifier rows are their
  own types (`NativeImageModelSpec`, `NativeClassifierModelSpec`), so a
  chat model that accepts images stays a chat row. The built-in rows are
  OpenRouter's: one classifier row (DE38b2) and four image-generating
  rows (DE38b3).
- **Reads.** Lists keep catalog order. `provider` filters and the lookup
  match provider and id exactly (the CLI's model lookup folds case; these
  reads do not). Available means the provider has configured auth (a
  runtime `--api-key` counts only for the provider it belongs to), plus,
  for chat rows, the account filter (Copilot's model list). The lookup
  takes provider and id as two strings and answers `None` on a miss,
  also for a row of another type. An unknown type, a provider that is not
  a string or a lookup without two strings raises `ValueError` with Pi's
  text in Python spelling.
- **What a script sees.** Each row is a new dict in Pi's keys: `id`,
  `name`, `api`, `provider`, `type`, `input`, `cost` (`input`, `output`,
  `cacheRead`, `cacheWrite`, `tiers` when set), then for chat `reasoning`,
  `thinkingLevelMap` (when set), `contextWindow`, `maxTokens`, for image
  `output`, for classifier `contextWindow`. The base URL, headers,
  compatibility data and anything of the auth state are never in it (Pi
  drops only `headers`), so they never reach the guest, the journal, a
  nested call's input, the output or inspection.
- **Snapshot and replay.** The three reads are the `models` namespace's
  declared globals (spread arguments, before the host's own globals; no
  host global may use `models`). The start pins their declarations, never
  the catalog. A live read answers from the catalog as it is then and is
  journaled before the script sees it; a replay answers from the journal
  without reading the catalog; a read after the catch-up may see a changed
  catalog or auth. An availability read stops when the call is cancelled.
  A catalog read has no call row.

Without `models` the tool declares no `models` namespace (DE38c1 binds the
host's catalog by default and adds the product option). The paid
`models.classify` and `models.generate_images` are DE38b
([model operations](#model-operations-de38b1)). Tests:
`tests/test_native_catalog_types.py` and
`tests/durable/test_durable_codemode_models.py` (Memory, SQLite, a cut
between an answer's journal commit and its delivery, a SIGKILL there and
reopened SQLite, planted credentials). See the
[work order](specs/2026-12-09-durable-de38-slices.md#de38a2-decisions-2026-12-11).

## Model operations (DE38b1)

`models.classify(model, context)` and `models.generate_images(model,
context)` are the two paid model operations of durable codemode scripts
(Pi durable `codemode/models.ts`, `createModelTools`). DE38b1 delivers
what each one runs below its hidden child (DE38b5 routes the two globals
to hidden children, see [paid model calls](#paid-model-calls-de38b5);
DE38b2 adds the OpenRouter classifier transport, see
[classifier transport](#classifier-transport-de38b2), DE38b3 the image
one, see [image transport](#image-transport-de38b3);
a child's usage is charged under
its internal name when it settles, see
[nested call usage](#nested-call-usage-de38b4)):

```python
from pipy_harness.native.model_operations import ModelCallOptions, ModelOperations
from pipy_harness.native.durable.codemode_model_calls import classify_call

operations = ModelOperations(
    provider_configured=catalog_state.provider_configured,
    classifiers={"openrouter": classifier_transport},  # b2
    images={"openrouter": image_transport},  # b3
)
result = classify_call(
    {"provider": "openrouter", "id": "some/judge"},
    {"state": {...}, "questions": {...}},
    catalog=TypedModelCatalog(catalog_state),
    operations=operations,
    options=ModelCallOptions(cancel=cancel_event, telemetry=span),
)
result.tool_result(tool_request_id)  # structured output, usage, error flag
```

- **The model.** Only the script model's `provider` and `id` count: they
  resolve, exactly, against the trusted typed catalog (Pi
  `resolveModel`). A URL, headers, an API or anything else the script put
  on the model is ignored, so the transport only ever sees the host's
  row. A model that is not an object with two string fields, an unknown
  model and a row of another type raise `ModelCallError` (a `ValueError`)
  with Pi's text in Python spelling, for example `"openrouter/x" is a
  chat model, not a classifier model. List the classifier models you can
  use with models.get_available_of_type("classifier").`
- **The context.** Checked after the model, before any request (Pi
  `checkClassifierContext`, `checkImagesContext`). A classifier context
  is `{state: {...}, images?: [image blocks], questions: {<id>:
  question}}`; a question has string `instructions` and is a `choice`
  (criteria map each label to a string), a `score` (a non-empty list of
  string levels, lowest first) or a `bool` (`{true: string, false:
  string}`). An image context is `{input: [...]}`, a non-empty list of
  `{type: "text", text}` and `{type: "image", data, mimeType}` blocks; an
  image-only input is accepted, as in Pi. A wrong shape raises
  `ModelCallError` naming the path (`context.questions.q1.instructions
  must be a string`) and the expected context.
- **The port.** `ModelOperations` (`model_operations.py`, Pi
  `Models.classify` and `generateImages`) takes the trusted row, the
  checked context and `ModelCallOptions(cancel, telemetry)` and calls the
  provider's injected implementation with a detached copy of the
  context. It never raises for an ordinary failure: a provider without
  the operation (`Provider x does not support classification`),
  unconfigured auth (`Provider is not configured: x`), a call already
  cancelled, classifier images for a model without image input, a
  transport exception and a malformed provider result (not JSON: NaN, a
  cycle, keys that collide once encoded; an unknown `stopReason`, no
  `answers`/`output`, a bad `usage`) become an
  error result in Pi's shape (`stopReason` `error`, or `aborted` once the
  call is cancelled, with `errorMessage` and the time), the first four
  without any request. Resolving the credential is the transport's job,
  from the host's auth.
- **The result.** Everything the port returns resolves (Pi
  `modelResult`): the structured output is the whole detached provider
  result (answers or output, `stopReason`, `errorMessage`, `usage`,
  `timestamp`, ...), the text is `classify <provider>/<id> done` or
  `... <stopReason>: <errorMessage>` (cut to 4096 characters), the usage
  is the execution's spend,
  and only `stopReason` `stop` is a success: a provider-declared failure
  resolves with its value and marks the call's row as an error.

Tests: `tests/durable/test_codemode_model_calls.py` (fake classifier and
image transports with their own counters). See the
[work order](specs/2026-12-09-durable-de38-slices.md#de38b1-decisions-2026-12-11).

## Classifier transport (DE38b2)

The host's model operations port classifies through OpenRouter's
TypeSafe System One endpoint (Pi pi-ai `api/typesafe-system-one.ts` and
`providers/openrouter.ts`). The built-in typed catalog holds one
classifier row, `openrouter/~typesafe/jev-latest`, available when
OpenRouter has configured auth:

```python
from pipy_harness.native.model_operation_hosts import host_model_operations

operations = host_model_operations(catalog_state, identity=client_identity)
result = classify_call(
    {"provider": "openrouter", "id": "~typesafe/jev-latest"},
    {"state": {...}, "questions": {"ok": {"type": "bool", ...}}},
    catalog=TypedModelCatalog(catalog_state),
    operations=operations,
    options=ModelCallOptions(cancel=cancel_event),
)
```

- **One request.** `POST <baseUrl>/systemone` with `{model, state,
  questions}`; a `bool` question goes out as System One `noul` and its
  answer comes back as `{type: "bool", probability}`, choice and score
  answers keep their probabilities and confidence. Images go before the
  state as `image_url` parts (OpenRouter's form; TypeSafe `assets` with
  the opt-in header and Clef's `images` list for rows that ask for them).
  Usage `{input_tokens, output_tokens}` is priced from the row.
- **Credentials.** The key and headers come from the host's auth at each
  call (runtime `--api-key` for OpenRouter, stored credential,
  environment, `models.json`; a `models.json` or registered `baseUrl`
  for OpenRouter moves the endpoint with them); the script supplies none
  of them. A credential echoed by the provider does not reach a result.
  Every text the result would keep (an error message, a whole error
  body, the parsed answers and usage) is compared with the credentials by
  its letters and digits only, with JSON escapes decoded at any depth, so
  separators, line breaks, quoting, padding, number formatting and
  escaping hide nothing; a text that carries one is withheld whole, or
  the call is an error, never rewritten. Limits: a header value or token
  with fewer than 8 letters and digits is not treated as a credential (it
  would match ordinary text; the key counts at any length, unless it has
  no letter or digit at all); a raw
  backslash right before a credential that itself contains `u` and four
  hex digits can hide an escaped copy of it; and encodings other than
  JSON's (base64, percent or HTML escapes) are out of scope: the rule
  guards against an accidental echo by the provider, which holds the key
  anyway.
- **No redirect, no retry.** A 3xx is refused (`System One API error
  (302): redirect refused`) and nothing is sent to its target; a 429, 5xx
  or broken connection is an error result after exactly one request (Pi
  retries twice; a paid call is not replay-safe).
- **Failures resolve.** Every failure is an error result with Pi's text
  (`System One API error (400): <body>`, `System One API did not return
  an answer for q1`, ...); once the call is cancelled its stop reason is
  `aborted` with the text of the failure that ended it (`This operation
  was aborted` when the cancel closed the request); the cancel shuts the
  open socket down, and
  each socket operation times out after 300 seconds. A
  provider without a classifier (every one but OpenRouter) gets
  `Provider <name> does not support classification` without a request.

The HTTP boundary (`model_operation_http.py`: `OperationHTTP`, the
redirect-refusing `UrllibOperationHTTP`) and the request, reply,
credential and error rules (`model_operation_replies.py`) are shared with
the image transport (DE38b3); tests inject a recording fake. Tests:
`tests/test_native_system_one_classifier.py`. See the
[work order](specs/2026-12-09-durable-de38-slices.md#de38b2-decisions-2026-12-11).

## Images fitted before they are stored

Bridge row B38, Pi 1.6 `createFitImagesExtension`. An image that is too large
or damaged makes a provider refuse the request, and since it stays in the
conversation, every later request too. A product session therefore changes a
tool result before its commit: the `pipy.fit-images` group has one `afterTool`
hook that prepares the images of every result the model gets (MCP servers,
extension tools, a script's `image()`), with the Pillow steps of the ordinary
session (`native/image_process.py`): converted, turned upright, and resized to
2000 x 2000 pixels and 4.5 MB. An image that cannot be prepared is replaced by
a note. The hook is installed last, so other hooks see the image as the tool
returned it, and the stored transcript never changes afterwards. The built-in
`read` fits its images itself; the result of a nested call goes to its script
unchanged.

Differences from Pi: the limits are Pi's defaults, because pipy's models
declare none; the notes are text behind the image, not a diagnostic;
with `images.autoResize: false` a PNG, JPEG, GIF or WebP image is stored
unchecked and only other formats are converted; and without Pillow (the
`images` extra) images are stored as they come. In a product session with only
the built-in tools and an SDK caller's own `tools`, no agent selects hooks, so
the tool task runs this one itself for the caller's tools, under the same
setting. The built-in `read` always resizes in a durable session. An embedding
host with its own registry installs `fit_images_extension()` itself. Tests:
`tests/durable/test_fit_images.py`.

## Image transport (DE38b3)

The host's model operations port generates images through OpenRouter's
chat completions endpoint with image output (Pi pi-ai
`api/openrouter-images.ts` and `providers/openrouter.ts`). The built-in
typed catalog holds four image rows, available when OpenRouter has
configured auth: `openrouter/black-forest-labs/flux.2-pro` (images
only), `openrouter/google/gemini-2.5-flash-image`,
`openrouter/google/gemini-3-pro-image` and `openrouter/openai/gpt-5-image`
(images and text). They are image rows, not chat rows: an OpenRouter chat
model that accepts images is still only a chat model, and
`models.generate_images` cannot reach it.

```python
operations = host_model_operations(catalog_state, identity=client_identity)
result = generate_images_call(
    {"provider": "openrouter", "id": "google/gemini-3-pro-image"},
    {"input": [{"type": "text", "text": "A dog"},
               {"type": "image", "data": "<base64>", "mimeType": "image/png"}]},
    catalog=TypedModelCatalog(catalog_state),
    operations=operations,
    options=ModelCallOptions(cancel=cancel_event),
)
```

- **One request.** `POST <baseUrl>/chat/completions` with one user
  message whose content is the input in order (text parts, images as
  `image_url` data URLs), `stream: false` and `modalities` `["image",
  "text"]` (or `["image"]` for a row that only returns images).
- **The output.** The first choice's text, then each image whose URL is
  a `data:<mime>;base64,<data>` URL, in reply order, as `{type: "text",
  text}` and `{type: "image", mimeType, data}` blocks; other URLs are
  skipped. The reply's `id` is `responseId`; `usage` is priced from the
  row (cached tokens as cache reads, `totalFromProvider` false) and kept
  when the rest of the reply is malformed or echoes a credential, as the
  call was billed. No choice (or a falsy one: `null`, `false`, `0`,
  `""`), or `images` absent, `null` or a string (Pi iterates its
  characters), is a success without image blocks; a reply without a
  `choices` list, with a first choice that is some other non-object or
  has no message object, or with
  `images` of another kind is `OpenRouter Images API returned an
  unexpected response`. A cancel that lands while the request waits for
  its response or reads the body aborts it (`aborted`); during connect
  and the TLS handshake the socket is not yet registered, so a cancel
  there takes effect once the handshake ends or the 300-second socket
  timeout fires; a valid reply the transport
  had already returned when the cancel lands stays `stop`, as in Pi, and
  a failure after it is `aborted`.
- **Shared with the classifier.** Credentials from the host's auth at
  each call (a `models.json` or registered OpenRouter `baseUrl` moves the
  endpoint with its key), the one credential-echo rule (over the text,
  each image's MIME type and data, the response id and the usage), no
  redirect (`OpenRouter Images API error (302): redirect refused`, its
  target gets no request), exactly one request (a 429, 5xx or dropped
  connection is an error result; Pi retries, a paid call is not
  replay-safe), Pi-shaped error texts with the `OpenRouter Images API`
  label, cancellation that closes the socket (`aborted`), and a call
  cancelled before it is sent sends nothing. Each socket operation times
  out after 600 seconds (the OpenAI SDK's request timeout). Every
  provider but OpenRouter gets `Provider <name> does not support image
  generation` without a request.

Tests: `tests/test_native_openrouter_images.py`. See the
[work order](specs/2026-12-09-durable-de38-slices.md#de38b3-decisions-2026-12-11).

## Paid model calls (DE38b5)

With a typed catalog and a model operations port, the durable `codemode`
tool gives scripts the two paid calls (Pi durable `codemode/codemode.ts`
`asToolCall`, `callTool`, `modelSlot`; `codemode/models.ts`
`createModelTools`):

```python
from pipy_harness.native.durable.codemode_tool import (
    CodemodeToolOptions,
    codemode_extension,
)

options = CodemodeToolOptions(
    models=TypedModelCatalog(catalog_state),
    operations=ModelOperations(provider_configured, classifiers, images),
)
registry.install(codemode_extension(options))
```

```python
judge = models.get_model_of_type("classifier", "openrouter", "some/judge")
result = models.classify(judge, {"state": {...}, "questions": {...}})
pending = [models.generate_images.submit(painter, {"input": [...]}) for _ in range(8)]
```

- **Declared with the reads.** The start pins `models.classify` and
  `models.generate_images` (spread) right after the three catalog reads;
  without an operations port neither the two globals nor their tools
  exist. The extension installs the hidden tools
  `pi_codemode__models_classify` and `pi_codemode__models_generate_images`
  next to the `codemode` tool: open parameters, an output schema that
  takes any value, callable only by tools, the default `unsafe` replay
  policy, implementations `pi.codemode.models.classify` and
  `pi.codemode.models.generateImages`. Their prefix keeps them out of
  `tools`, `ALL_TOOLS`, `search_tools`, `describe_tool`, namespaces and
  the section.
- **A paid call is a tool call.** As the run reports it, the call becomes
  a call of the hidden tool with the same id (Pi `asToolCall`), before
  its row or any replay match: arguments `{"model", "context"}`, a
  missing one `None`, a model that names a provider and an id reduced to
  those two (a URL, headers or anything else on it never reaches the
  child's input, receipt or row). From there it is a nested call keyed
  `c<id>`: its row shows the public name (`models.classify`), a rerun
  reattaches to the key, an earlier attempt's key with another model or
  context diverges, and the child's usage is charged under the hidden
  name when it settles. The child runs DE38b1's checks with its own
  cancel event and the telemetry span of the phase running it; a lookup
  or validation failure is the child's error result with the message as
  its error diagnostic, so the script's call raises `ValueError` with it
  and nothing is sent; a provider-declared failure resolves with its
  value and an error row.
- **Four at a time per script.** At most four paid calls of one attempt
  run (classify and generate_images share them, a reattaching replay
  too); the others wait in issue order and take the slot a finishing
  call hands on, so no later call overtakes a waiter, and they are
  admitted in that order (one handoff at a time, each until its admission
  passed), while their children run together. Ordinary tools and
  catalog reads never wait for a slot. A waiter that gets its slot after
  the script ended gives it back and admits nothing; the end wakes every
  waiter, whose row is then `cancelled`.
- **Side by side.** The paid calls' children run concurrently: a nested
  call handed over as a leaf (`execute(..., leaf=True)`, a tool that makes
  no nested calls of its own) is started by the scheduler's owned drain
  as a task of its own (end and seal checks at each reservation, the
  drain's failure boundary around each child), and the drain ends only
  when none runs. A script's ordinary nested tools and other owned work
  still run one at a time (DE25e runs only a model's parallel round
  concurrently). A tool's `invoke` runs on a thread of
  its own, not on the loop's default executor that the session's commits
  share, so four providers blocked until their cancel never keep the
  commit that publishes the cancel from running.
- **The end of a script.** A paid call handed over before the script
  ended but whose admission commit comes after the end admits nothing:
  its admission checks the script's stop in its own commit, so no child
  is created and no request is sent (script end, timeout, host abort,
  divergence). A stop that lands while the commit is written leaves the
  child admitted but never started (checked again right before the
  start), and the closing commit ends it: no request either. An ordinary
  tool call keeps the earlier rule: handed over
  before the end, it is admitted and ended unrun by the closing commit.
  Children already running are ended by the closing commit and see their
  cancel.

Tests: `tests/durable/test_de38b5_model_children.py` (Pi's hidden-call,
failure, validation, eight-at-once and waiter cases through the real
guest on Memory and SQLite; independent scripts; admission in slot
order; the end before and during admission and with running children
four ways; SIGKILL between a child's
admission and its settlement and inside a slot wait, reopened SQLite).
See the
[work order](specs/2026-12-09-durable-de38-slices.md#de38b5-decisions-2026-12-11).

## Paid model call recovery and images (DE38b6)

The paid calls through the real guest after a crash, their rows and the
generated-image note (Pi durable `codemode/codemode.ts` `callTool`,
`countImages`, `finishRow`; `codemode/output.ts` `formatResult`):

- **Crash cuts.** A paid call killed before the issued count that lets
  it launch is committed left nothing: no key, no request; the rerun
  makes it once. Killed inside its provider request (the unsafe child
  admitted and started), the reopen ends the child interrupted without
  sending it again: the script's call raises `ValueError`, its row is an
  error, nothing is charged. Killed after the child's receipt but before
  the script got it, after its journal entry, or after the script's
  stored outcome, the rerun reattaches to the key (or returns the stored
  outcome) with no request: one child under `c<id>`, its charge once, the
  script's store write applied once by the call's receipt. A second kill
  and reopen changes none of it (after the stored outcome the rerun
  returns it without deciding again).
- **Another call at a historical key.** A rerun whose call at an
  admitted key is the other operation, has another context or model, or
  is another call at that id (an extra call before it) diverges before
  any new child or request.
- **Rows.** A provider-declared failure (`stopReason` other than `stop`)
  resolves with its whole value and gives an error row; the row has no
  `error` text (Pi's `finishRow` takes a resolved call's error
  diagnostics only), so the hidden tool's name never shows. A lookup or
  validation refusal rejects and its row carries the message.
- **Generated images.** Each `models.generate_images` result counts its
  `output` items of type `image` (Pi `countImages`), whatever its stop
  reason; when the script showed no image at all, the result gets Pi's
  note "models.generateImages() returned N image(s) that the script did
  not show" once, with the sum over its calls, before the output is cut,
  as part of the text: `output.txt` holds it whole, the preview's tail
  keeps it when the token budget leaves room for it (a very small
  `max_output_tokens` cuts it, as in Pi). Any shown
  image, also one the script made itself, suppresses it; a shown image
  keeps DE37's saved-path label before its block. A call answered on a
  rerun by reattachment counts its own result, each call once, so a
  resumed script notes the same count (Pi counts only the calls an
  attempt ran itself, so its replay drops them; a declared difference).

Tests: `tests/durable/test_de38b6_model_recovery.py` (five cuts on
Memory as a copy of the committed state and as a SIGKILLed host with
reopened SQLite, each resumed twice; three historical mismatches on
both; declared failures and refusals, seven note cases and a cut output
through the guest on Memory and SQLite). See the
[work order](specs/2026-12-09-durable-de38-slices.md#de38b6-decisions-2026-12-11).

## Durable code mode in the hosts (DE38c1)

The durable hosts install durable code mode as one unit
(`durable_codemode.codemode_unit`, Pi durable `createCodemodeExtension`):
the `codemode` tool, its two hidden model tools and the `codemode`
section, after the extension and MCP tools and before `tool-search`.
Scripts get the five `models` functions, answered from the host's model
catalog (`TypedModelCatalog` over `ProviderCatalogState`, DE38a2) and run
through its native transports (`host_model_operations`, DE38b2/b3); the
tool's description then names them (Pi `codemodeDescription(models)`,
another revision of the `codemode` tool). The MCP servers' namespaces
(`mcp__<server>`) group their tools for the section and `search_tools`.

- **When.** The explicit hosts (`pipy durable start`, `resume`, `tui`,
  `rpc`) install it when an MCP tool is reachable only from scripts
  (`codemode` exposure) while `autoEnableCodemode` and the `codemode`
  built-in extension are on, as they install `tool-search` for a
  deferred tool. The ordinary routes under the durable policy (the default)
  install it where the ordinary session registers its code mode: the
  selection names `codemode` (`--tools`, a `+codemode` modifier,
  `defaultTools`, or a pattern such as `*` that matches it, DE44zb) or a
  `codemode` server
  activates it (`autoEnableCodemode`), the built-in extension is on and
  the filters keep it; the ordinary SDK only with
  `codemode=CodemodeOptions(...)`. With code mode the ordinary routes
  also bind the code-mode and deferred tools the filters keep, which
  scripts reach, the MCP resource tools of a code-mode server among them
  (DE44y; DE44l refused them as `mcp_resources`). `--no-tools` installs nothing and
  probes nothing.
- **Credentials.** The scripts' catalog and paid calls read the
  credentials the catalog reads: the process environment, the auth
  store and `models.json`. The session's runtime key
  (`--api-key`, an SDK profile's `runtime_api_key`) belongs to the
  session's model endpoint, and a script row of the same provider name
  may name another (a gateway or `baseUrl` override), so it is never
  given to scripts; the ordinary session gives `--api-key` to its
  scripts' starting provider (a declared difference).
- **Models off.** `CodemodeOptions(models=False)` (SDK) or
  `CodemodeChoice(models=False)` (`open_host_agent`) installs the tool
  without the `models` functions, their hidden tools and their
  description; no catalog or operations port is built.
- **Not installed.** A workspace tool named `codemode`,
  `pi_codemode__models_classify` or `pi_codemode__models_generate_images`,
  or an extension named `codemode`, keeps its name and the unit is not
  installed (`pipy: codemode is not installed: the workspace already has
  ...`), decided before any probe or port. Without the optional runtime
  the ordinary session's probe fails and nothing is installed
  (`pipy: codemode unavailable: ...`), so the model is offered no
  `codemode` and no script can reach a provider; a runtime that fails
  after the probe ends the script before its first call.
  Under `codemode.mode: "only"` the ordinary routes offer the model
  `codemode` and the tools scripts cannot call (DE44zb): the `direct`
  tools scripts call are bound callable by tools only, as Pi durable's
  `modelTools: [codemode]`; the tool keeps Pi durable's description and
  section, which lists them. A tool durable scripts could not reach (the
  `pi_codemode__` prefix, a script identifier another tool shares)
  refuses `codemode` naming it.
- **Hidden.** The two internal tools are in no model declaration, not in
  `tools`, `ALL_TOOLS`, `search_tools`, `describe_tool` or the prompt
  section; they are in the store's catalog (implementations
  `pi.codemode.models.classify`, `pi.codemode.models.generateImages`).
- **The catalog changes per run.** Installing, removing or switching
  `models` changes the bound catalog. On the ordinary routes the change is
  taken at the next run boundary like any other (DE44p): a store created
  with code mode and continued without it (runtime gone, `models=False`,
  `autoEnableCodemode` off), or a store created before DE38c1 that a code
  mode server now changes, offers the new catalog from its next run on,
  and a run recovered across the change keeps its own catalog. The
  explicit hosts keep the existing refusal (`incompatible`) before any
  provider call.
- **MCP exposure.** An MCP tool port remembers the exposure it was
  published with (`McpToolPort.mcp_exposure`), so a tool bound without its
  server's configuration keeps `codemode` apart from `deferred`.

Tests: `tests/durable/test_durable_codemode_host.py` (explicit host:
code-mode server, auto-enable off, built-in extension off, models off,
missing runtime, name and extension collisions, mixed
direct/deferred/codemode/hidden exposures, the port-only exposure,
`--no-tools`; a script through `pipy durable start` and `pipy durable
rpc` with the injected catalog and classifier, reopened on SQLite with
nothing rerun; another catalog refused before a provider call; a missing
or failing runtime makes no provider call; ordinary routes: `--tools
read,codemode` without MCP continued by a second print, `defaultTools`,
auto-enable on and off, missing runtime, `codemode.mode: "only"`,
`--no-tools`, an extension `codemode`; the SDK with and without
`CodemodeOptions`, `models=False` and `mode="only"`). See the
[work order](specs/2026-12-09-durable-de38-slices.md#de38c1-decisions-2026-12-11).

## The pinned codemode models comparison (DE38c2)

The five `models` functions and the generic globals are compared with Pi
durable 1.12.0 in phase `codemode-models-v1`
([reference](durable-reference.md#codemode-models-comparison-de38c2)):
Pi's seven `codemode-models.test.ts` cases (catalog without headers,
hidden classify with its usage, a declared failure, a bad context, eight
calls four at a time, waiters after the script ended, generated images
shown or not) and the counter global across a restart, run in Python on
Memory and SQLite with a provider of Pi's rows. Results and rows in
order, stopped waiters, request counts and the high-water mark of four,
the image note, structured errors, redaction (the planted header in no
stored commit) and each child's spend equal Pi's after the declared
differences: the native internal tool names, the Python public names, the
effective model argument (provider and id), a refused call's child
completing with an error result, and Python error spelling. The manifest
records every other declared difference of DE38 one by one with its
owner, and three negative controls (a fifth start, a leaked header, a
double charge) are reported. `scripts/durable_codemode_models_probe.py`
probes each operation live when the host has OpenRouter auth.
Tests: `tests/durable/test_codemode_models_comparison.py`,
`tests/durable/test_codemode_models_phase.py`,
`tests/durable/test_codemode_models_probe.py`. See the
[work order](specs/2026-12-09-durable-de38-slices.md#de38c2-decisions-2026-12-12).

## The durable codemode store (DE37a)

What scripts `store()` and `load()` lives in `pi.codemode.store` (Pi
`CodemodeStoreDoc`), a document of the conversation: `{"values": {...}}`,
rewindable, forked as of the fork's entry and checkpointed after 64
deltas (historical reads and forks are unchanged by checkpoints).

- **Pinned at the start.** A call's first commit copies the store's
  values into `start.store`; the script's `load()` reads that copy, on the
  first run and on every rerun, whatever another call wrote since.
- **Written with the receipt.** A successful script's writes (deletes,
  then sets) are stored with its result as `pendingWrites` and applied to
  the store in the commit that saves the call's receipt, after `afterTool`
  (the registration's `on_receipt` hook, which `_Tool.run` calls with
  `completed` true only when the port returned a valid result that was not
  an argument refusal). So an abort, a restart limit, a port that failed
  or a receipt that rolled back before that commit leave the store
  unchanged, as the model is told the call did not complete; a rerun
  returns the stored result and its receipt applies the writes once. A
  result `afterTool` rewrites to an error still applies them (the script
  succeeded). A failed script, a divergence and every refusal change no
  value. Pi applies the writes with the result; native with the receipt
  (a declared difference).
- **Values are JSON texts.** Each key maps to the JSON text `store()`
  wrote, normalized by the host, so `1` and `1.0`, `0.0` and `-0.0` and
  integers beyond 2^53 load as written. `store()` refuses a key or a
  value holding a surrogate code point (`ValueError`), which the wire
  could not carry unchanged; the ordinary codemode tool shares the
  prelude and the refusal.
- **Separate from the ordinary store.** The durable tool never reads or
  writes `codemode-store` custom entries, and the ordinary loop never
  reads `pi.codemode.store`; legacy import does not carry custom entries
  over, so a session moved to the durable host starts with an empty store.

Upgrade: the prelude changed, so a call interrupted under DE36 whose start
recorded its fingerprint is refused on its rerun ("the sandbox changed
since it started"); run the script again. One without a recorded
fingerprint replays with its start's empty store.
Tests: `tests/durable/test_durable_codemode_store.py` (Memory, SQLite
reopened between steps, SIGKILL before the receipt, inside it, after it
and before the result's commit). See the
[work order](specs/2026-12-08-durable-de37-slices.md#de37a-decisions-2026-12-10).

## The durable codemode result (DE37c)

A script's own outcome is stored in Pi's layout (`durable.codemode_output`,
a port of Pi `output.ts`'s `formatResult`) as content blocks: a header
block ("Script completed" or "Script failed", "Wall time <s.s> seconds",
"Output:"), then the script's text items (`==> text N/M <==` when there are
several), its `print()` output in one `<console_output>` block, on failure
"Script error:" with the error and the calls already made (the names and
statuses of its `details.calls` rows, DE37b), and its images,
adjacent texts joined. A Python script returns no value, so there is no
value item. The model reads the text blocks joined by newlines (an empty
line after "Output:"); a result with an image carries the image blocks.
An outcome the call decided itself (a refusal, a divergence, a passed
deadline) is its text alone, without a header, and writes no file.

- **Within the native bound.** The tool declares no output limits, so its
  result stays within the native bound of 50 KiB (51 200 UTF-8 bytes) and
  2000 lines, and the native truncation never cuts it again. Text past
  `min(max_output_tokens * 4, 12 800)` UTF-16 units or 1900 lines is cut to
  its start and end (at most 6 400 units and 950 lines each, less when the
  fixed lines are large), with Pi's warning lines, and never inside a
  character. Pi's tool allows 4 MiB and 100 000 lines, so a long result is
  cut sooner than Pi's.
- **Output files.** The whole text of a cut result is written to
  `output.txt` and named in its last line (`[Full output: <path> (read
  with offset/limit)]`) and in the result's `details.fullOutputPath`; read
  it with `read` and `offset`/`limit`. Each image is written to
  `image-<n>.<ext>` (an image shown twice is written once) and shown after
  a one-line label `[Image saved to <path> (<mime>, <n> bytes)]`; at most
  16 images are shown, the rest are written and counted in one line
  (`[<n> more images: <s> saved to <dir>, <f> could not be saved]`). The
  files go to one directory per call, created with the call's environment
  (`pi-codemode-` in its temp directory) and recorded in
  `pi.codemode.run`'s `outputDir` before the first file is written, so a
  rerun after a crash writes the same paths. Directories are never deleted.
- **Failed writes keep the result.** Without an environment, or when a
  write fails, the label or the full-output line says why ("no execution
  environment", the environment's error made one line and cut to 200
  characters), and the result is kept. A created directory whose path is
  over 512 UTF-8 bytes or holds a control character is not used.
- **Details and lifetime.** The stored result's `details` (the tool
  result's `details`) hold `calls`, one row per tool call (DE37b, below),
  and `fullOutputPath` when the text was cut and `output.txt` was written.
  The output directory outlives the call: pipy never deletes it, as Pi
  does not; it lives as long as the environment's temp directory does, and
  the recovery docs point to `output.txt` only for a result whose
  full-output line names it.
- **Pinned against Pi (DE37d).** Phase `codemode-output-v1` runs Pi's
  `formatResult` over 31 layout cases (text, console lines, values, the
  four error kinds, wall times, generated-image notes, images, failed and
  missing writes, cuts by units, lines, CJK and an astral boundary, more
  than 16 images) with Pi's limits and with the native bound; native
  `format_result` equals the native-bound capture under three declared
  projections: a writer's error made one line (`error-label`), a cut that
  keeps whole characters (`cut-boundary`) and at most 16 images shown
  (`images-shown`). Pi's own limits cut only where the native bound does
  ([the phase](durable-reference.md#codemode-output-comparison-de37d)).

Tests: `tests/durable/test_durable_codemode_output.py` (`format_result`
with a recording writer; the tool on Memory and SQLite with a local
environment, the durable `read`'s image shown with `image()`, SIGKILL after
`output.txt` and after `outputDir`'s commit). See the
[work order](specs/2026-12-08-durable-de37-slices.md#de37c-decisions-2026-12-10).

## The durable codemode result mapping (DE37b)

What a script gets for `tools.<name>(args)` follows Pi's `outcomeOf`:

- **Values.** A tool with an output schema returns its structured value,
  also from an error result that carries one; on a success without one,
  `None`. A schema-less tool returns its text without images (Pi
  `textOf`), bounded by the output limits stored with its result, as the
  model reads it.
- **Errors.** Any other error raises `ToolError`. Its message is, in this
  order: the Harness's reason, for an error the Harness wrote (a
  `beforeTool` block, an unavailable tool or invalid arguments that stayed
  an error after `afterTool`, an argument refusal the tool raised, an
  interruption, the restart limit, a tool that raised, or a nested call
  that faulted, was orphaned, held or ended without a receipt); else a
  schema-less tool's text; else its error diagnostics; else
  `Tool <name> failed`. Such a Harness error never returns a value, even
  one an `afterTool` hook added.
- **`structured_output`.** A schema-less tool's `ToolError` carries its
  text as `structured_output` (Pi's `error.structuredOutput`), `""` for a
  Harness error (also a call refused by its arguments alone, live and
  replayed); a structured tool's error has none. The attribute is
  absent otherwise, and a submitted call's every `.result()` raises with
  the same value. A reply too long for `reply_bytes` with it is the
  size-limit `ToolError` without it.
- **Call rows.** Every stored outcome, refusals and divergences included,
  carries `details.calls` (the tool result's `details`): one row per tool
  call, by id, with the name, the arguments as compact JSON cut to 200
  characters, `status` (`ok`, `error` for an error result even when the
  script got a value, or `cancelled` for a call still running or never
  launched when the outcome was decided), `durationMs` (the nested task's
  own span, from its first run to its end, live and on a replay; measured by
  the attempt when the call made no task, absent for a `cancelled` call) and
  an error's message cut to 500 (for a call whose script got a value, its error
  diagnostics, and no `error` without any, as Pi's `finishRow`; DE38b6).
  A rerun rebuilds them from the replayed calls. A
  script's own outcome takes the rows once: they are its failure's call
  summary and its `details`, beside `fullOutputPath` when its output was
  cut (DE37c, as Pi's `complete`).
- **Cut text** (Pi 1.8). When a schema-less tool's text was cut, the script
  gets the kept part and the model a `nested_output_truncated` warning after the
  result: the tool, what was dropped and the file with the whole text, if the
  tool named one. The first five calls are named, the others counted. A
  structured tool's cut preview is not reported, since the script got the value.
- **A deadline that passed while nothing ran** (Pi 1.11). The call ends as a
  failed script with `Script timed out: its deadline passed while it was not
  running.` and lists the calls it had made from their stored results. No worker
  starts; a call without a result is `cancelled`.

A direct call of a tool only scripts may call fails `tool_unavailable`. While
the model is offered `codemode`, the text says to call it from a script (Pi
1.11).

Live and replayed calls map alike: the nested call's stored output records
the Harness's reason (`rejection` for a nested call's call-phase rejection
or argument refusal while it stays an error, `ended` for a call the
Harness ended without a receipt), and the mapping reads it, the stored
diagnostics, ending and limits. The model-facing projection is unchanged.

Upgrade: the module version is 2 and the prelude changed, so a call
interrupted under an earlier code mode is refused on its rerun ("it
started under code mode version 1, this is 2"); run the script again.
Tests: `tests/durable/test_durable_codemode_mapping.py` (Memory and
SQLite, live and replayed after a SIGKILL). See the
[work order](specs/2026-12-08-durable-de37-slices.md#de37b-decisions-2026-12-10).

## Codemode recovery guide (DE36d)

A durable `codemode` call survives a restart by running its script again
from the pinned start and handing it the results it got before. In short:

- **What a rerun does.** It starts the worker from the stored start (clock,
  seed, tools, limits, deadline), checks the sandbox's fingerprint, answers
  every journaled call from the journal, in journal order with its recorded
  clock value, checks every count an earlier attempt recorded, then checks
  the calls it holds against the keys an earlier attempt admitted and goes
  on live. The script sees the same results, clock values and random
  numbers as before, so it makes the same calls.
- **What is never rerun.** A tool call whose result was journaled, or whose
  nested call `c<id>` finished, is never run again: a replay reads the
  stored result, and a held call reattaches to its key. Only a tool that
  was running when the process died runs again on the reopen, as its own
  replay policy says (as for any tool call). A stored outcome is returned
  without a worker.
- **What diverges, and what the model sees.** A rerun that makes another
  number of calls, calls another tool or global, passes other arguments,
  waits without a call it made before, ends where it went on before, or
  runs under another sandbox fingerprint or code mode version ends the
  call before any new effect. The model gets an error result: "The script
  took a different path when resumed after a restart: <what differed>",
  "The script cannot resume: the sandbox changed since it started (<old>
  -> <new>).", or for another code mode version "The script cannot
  resume: it started under code mode version <old>, this is <new>." (a
  start written before DE36a, without pinned limits: "The script cannot
  resume: it was started by an earlier code mode."). Nothing the rerun
  would have done after that point runs,
  and the nested calls an earlier attempt left running are ended in the
  same commit.
- **The limits of determinism.** A script is deterministic for its start
  and results, with these declared exceptions (DE35 decision 8): file
  metadata and directory order under `/lib` come from the host's copy of
  the pinned runtime, and `time.sleep` sleeps in real time. A script that
  depends on them, or on anything outside its start and results, is not
  supported. Where such an input changes what the rerun checks (the calls
  and their arguments, the counts, where the script ends, the calls an
  earlier attempt admitted), the rerun diverges before any new effect;
  past the point the earlier attempts reached, the script runs live and
  nothing compares it with them.
- **What to do after a divergence.** Run the script again: a new
  `codemode` call has a new start and runs live. The tool calls the
  diverged call already made are not undone, so a script whose calls have
  effects should check what is already done before it repeats them. A
  divergence is not repaired by editing the stored journal; when a script
  diverges again, remove what it depends on beyond its start and results.

Evidence: the restart stress test
(`tests/durable/test_codemode_replay_stress.py`: three scripts that mix
sequential and submitted tool calls, discovery globals, clock and
randomness, SIGKILLed with 30 seeds each on SQLite after a journal or
count commit, a delivery, an admission or the outcome, and rerun after
the reopen until the call settles; and seeded in-process reruns on Memory)
ends every run with the uninterrupted output, each key admitted once and
nothing admitted before the rerun's barrier passed. The native replay
fixture `codemode-replay-v1` pins the rerun traces of Pi's restart and
divergence cases on Memory and SQLite
([the fixture](durable-reference.md#native-codemode-replay-fixture-de36d)).

How long a rerun takes to catch up grows with the journal. On atlas (M5
Max, macOS 27.3, Python 3.15.2, SQLite 3.53.1, a quiet host), a call
whose real pinned guest made 100 sequential tool calls before a SIGKILL
reopens from its SQLite file and delivers the 100 journaled results in
1.66 s (median p95 of ten reopens over five samples; 1.77 s to the stored
outcome; peak RSS 0.13 GB), against 5.74 s on the pre-switch build
(DE45q6). Catch-up after 1,000 calls is still being measured: about 35 to
40 s on main under load (DE45g7 trials), 401 to 408 s on the pre-switch
build (three quiet samples, DE45q6 and DE45q7).
These are per-host values, not limits
([cells](specs/2026-12-09-durable-de45-slices.md#de45q6-night-quiet-window-on-atlas)).

What a durable `codemode` call finds after its process dies depends on the
last commit before the death. Every case ends without running a finished
tool call again:

| Death after | Stored | The rerun |
| --- | --- | --- |
| The tool task started, before the first commit | nothing of the call | a first attempt: new start, clock and seed |
| The start pin, before the fingerprint | `start` without `fingerprint` | the worker from the pinned start; the fingerprint is recorded, the first run's calls are released at its acknowledgement (DE36b) |
| The fingerprint, before any admission | `start` with `fingerprint`, no journal entry | as above, the fingerprint checked |
| An admission, before its result's journal commit | the nested call `c<id>` admitted, not journaled | release (DE36b): the held call is checked against the key and reattaches to it; the tool is not run again if it finished |
| A journal commit, before its delivery | the entry without `issuedAfter`; the nested call `c<id>` settled | replay (DE36a), then release and live continuation (DE36b); nothing run again |
| A delivery, before the next count commit | as above | as above |
| The outcome | `result` | the stored outcome, without a worker |

Before it starts a worker, a rerun checks the module version, that its
start pins the run's limits, and the deadline, each a stored error of its
own (a start written before DE36a: "The script cannot resume: it was
started by an earlier code mode."). Nested calls an earlier attempt left
running end in the commit that stores the rerun's outcome (DE36a2).

**Replay (DE36a).** A rerun with journal entries starts the worker from
the pinned start, with the pinned limits and the time left until the
pinned deadline, whatever is configured now. It checks the sandbox's
fingerprint before anything is delivered ("The script cannot resume: the
sandbox changed since it started (<old> -> <new>).", also when the run
ended before the check ran) or records a missing one. It then answers each
journaled call as the first attempt answered it, in journal order with its
recorded clock value: a discovery global from its recorded outcome, a tool
call from the call admitted under its key `c<id>` (read first; the stored
result, the tool is not run again), a tool call refused by its arguments
alone from the refusal text its entry records. Every count an earlier
attempt recorded must match (a missing one is recorded). A difference
ends the call with a stored error that starts "The script took a different
path when resumed after a restart:" (another count, another call, another
tool or other arguments at a key, a call without a key or refusal, a script
that waits without a call it made before); the run is cancelled after the
error is stored and nothing is admitted. A script that ends within the
journal stores its own outcome, unless an earlier attempt went on past
that point (DE36c, below).

**Release (DE36b).** Calls the journal does not have are held until the
replay caught up (the script acknowledged its last replayed result) or,
for a rerun without journal entries, until the script's first run
acknowledged; by then every recorded count matched, so the script has
made every call an earlier attempt could have admitted. One read checks
every held call, in call-id order, against the call an earlier attempt
admitted under its key `c<id>` (also one still running): a global where a
tool call was admitted, another tool or other arguments (the keyed
executor's equality: object key order and `1.0` for `1` count) end the
call with "The script took a different path when resumed after a
restart: call <id> is <call>, but was tools.<name>(<JSON>)", and nothing
launches. Otherwise the held calls launch, each once its count is
committed, under their keys, so a key an earlier attempt admitted returns
that call (its stored result, or the running call once it ends) instead
of running the tool again; a key refusal at a launch diverges too. The
call then goes on live: later calls are new. Tests:
`tests/durable/test_durable_codemode_release.py`.

**Divergence and cleanup (DE36c).** Every way a rerun can differ from an
earlier attempt ends the call before any new effect, with the stored
error "The script took a different path when resumed after a restart:
..." and never the script's own output:

- **Ending too early.** A rerun whose script ends while it processes a
  replayed result (or in its first run) diverges with "it ended after
  result <seq>, where it went on before" when an earlier attempt
  acknowledged that result (it recorded a count after it) or journaled a
  call the rerun never made, also without a recorded count. A rerun that
  ends where the earlier attempt ended stores its outcome. The fingerprint
  check comes first: a rerun that ends too early under another
  fingerprint stores the fingerprint refusal.
- **No new effect.** A call the earlier attempt never made is held until
  release, so a replay that diverges admits nothing, also when the script
  already made such a call; at release every held call (a global too) is
  checked before any launches. Argument previews in the stored text are
  cut to 200 characters, so a divergence at large arguments is still the
  call's result.
- **Cleanup.** The commit that stores the outcome or the divergence ends
  every live nested call of the call `aborted`: a call the script left
  running when it ended, and a call an earlier attempt admitted that the
  rerun never made again. A call the script made before it ended but whose
  count was not yet committed is never launched; one launched before the
  end whose admission was still under way is admitted and ended in that
  commit, before its tool runs.
- **A sandbox ended from outside.** When the worker of a run dies by a
  signal the run did not send (someone killed it, or it crashed) before
  reporting its exit, the attempt waits up to 2 seconds for the tool
  call's cancel event. If it fires, the host is closing: nothing is stored
  and the reopen replays the script. Otherwise the host lives on and the
  call ends with the script's sandbox failure "the worker ended by signal
  <n>", so it does not hang. A sandbox error from a worker that did not
  end by a signal (a memory trap, a protocol violation) is the script's
  outcome without that grace; when the worker sent no exit report, the
  run first looks for up to a second whether a signal ended it.
- **Another module version.** A rerun whose start names another code mode
  version is refused before any worker starts, its journal untouched.

Tests: `tests/durable/test_durable_codemode_divergence.py`.

**The attempt's end (DE36a2).** An attempt ends its nested calls itself,
in one commit with its outcome, so a codemode call never waits on a child
that runs until it is aborted:

- **Nothing launches after the stop.** The attempt's stop is set under the
  lock that admits nested calls (`DurableNestedCalls.stop`), on every way
  the attempt ends: an outcome it decides, an unexpected error, and the
  script's own end, which the run's I/O thread reports (`on_finished`)
  before the worker is killed or the run counts as finished. A call is
  either admitted before the stop or admits nothing.
- **One closing commit.** Before it stores the outcome the attempt waits
  until every call it launched passed its admission and the journal
  commit in flight landed. The commit that stores the outcome then ends
  every live nested child of the call, of this attempt or an earlier one,
  `aborted` (`end_nested`, as a settling caller does), so the tool's
  settlement finds nothing live. A crash before that commit leaves neither
  the outcome nor ended children, and the rerun decides again; a commit
  that landed before its acknowledgement was lost is found by the reopen,
  which returns the stored result (or, with the restart budget used up,
  ends the call with the restart-limit error, as for every tool).
- **An unexpected error is the call's result.** It is stored as "Code mode
  failed: an internal error ended the script." (never the exception's
  text) in the closing commit. Only a host that is closing (the tool
  call's cancel event fired, or the commit line was sealed by a healthy
  close) stores nothing, and the reopen replays. An abort that wins while
  the closing commit waits stores nothing and its own path settles the
  call. Any other failure of the closing commit fails the session, so
  nothing waits on a live child, and the reopen replays.
- **An ended child stops.** When a published commit makes the row of a
  running task terminal through an abort mark (such as `end_nested` in its
  caller's commit), the scheduler signals that task before the publication
  returns, and sets the cancel event of a tool already in its port in the
  same step. A tool's worker enters its port only through
  `TaskSignal.claim()`, so a child ended before its port is never invoked,
  and one already running is cancelled cooperatively. A task that
  publishes its own outcome is not signalled by it.

Tests: `tests/durable/test_durable_codemode_closing.py` (Memory, SQLite,
SIGKILL before the closing commit, a lost acknowledgement, a closing
commit that fails, an abort and a healthy close while it waits).

Two things make a replay possible. The start (`startedAt`, `seed`, the
effective `deadline`, the tools, namespaces, globals, `maxOutputTokens`,
the script `limits`, `store`) and the
sandbox's fingerprint are stored before any call is admitted, and the
deterministic run makes the same calls for the same start and results
whatever the host: the native trace fixture `codemode-journal-v1`
(`tests/fixtures/durable/codemode-journal-v1.expected.json`) pins the
DE35a probes, seven first-attempt traces on Memory and SQLite and the four
SIGKILL cuts for one start (rewritten by DE36a: the pinned limits and
deadline, the journaled refusal, the replaying cuts; by DE36b: every cut's
rerun resumes to the uninterrupted outcome; by DE37d: a script with a store
write, a call row, an image and a cut output, each trace with the store
values after the receipt and the output files), and passes unchanged under every supported
host Python (3.11–3.15) with the pinned guest. Its manifest pins the Pi
sources it follows, the native closure and the declared differences to
Pi: Python instead of JavaScript, the fingerprint's parts, the random
stream, the clock while the interpreter starts, weak references, the
declared limits (file metadata under `/lib`, real sleeping), keyword
arguments of the globals, the module version,
the store's text form, its writes with the receipt and the separate
ordinary store (DE37a), the output bound and the layout's differences
(DE37c), the error property's spelling and the call
rows (DE37b), model globals
(DE38) and nested calls that run in turn (a script's nested calls are not
a parallel round; DE25e). Not a Pi capture: the
pinned comparison of the durable tool is DE38c's. See the
[work order](specs/2026-12-08-durable-de35-slices.md#de35c-acceptance) and
[the fixture](durable-reference.md#native-codemode-journal-fixture-de35c).

The native replay fixture `codemode-replay-v1`
(`tests/fixtures/durable/codemode-replay-v1.expected.json`, DE36d) pins
what a rerun does after an in-process cut, on Memory and SQLite with one
value each: replay in journal order, arrival order, globals from the
journal, release of a rerun without entries, a count recorded on replay,
and one rerun per divergence text (count, first run, a wait without a call,
global arguments, target, an admitted key's arguments, fingerprint, ending
too early), each with the journal it found, the rerun's calls, idles,
deliveries, launches and admissions, the stored journal and outcome, the
nested keys and the tool runs. Its manifest carries
`codemode-journal-v1`'s declared differences and DE36's: globals without
effects until DE38, a sandbox ended from outside (a bounded grace),
`earlier` as one read, the keyed executor's stricter JSON equality, the
journaled local refusal, live children ended in the closing commit, the
pinned limits, argument previews cut to 200 characters and the `describe`
spelling. See the
[work order](specs/2026-12-08-durable-de36-slices.md#de36d-acceptance).

## The pinned tool-search comparison (DE34e)

Reference phase `tool-search-v1` compares DE34a's ranking and DE34b's tool
with Pi durable 1.12.0, in the pinned Node (26.13.0):

- **Ranking.** Pi's `rankDocuments` and `tokenize` over DE34a's cases
  (`tool-search-rank-v1.expected.json`): every ranking is Pi's; `tokenize`
  differs only for the nine inputs in scripts written without spaces
  (character bigrams instead of ICU's dictionary words).
- **The tool.** Pi `tool-search.test.ts`'s six scenarios and the tool's
  errors and limits, captured on Pi's MemoryStorage and Node SQLite over the
  faux provider (`tool-search-v1.expected.json`), run natively on Memory
  and SQLite with a reopen: the tools each request offers, the
  `tool_search` declaration (Pi's, byte for byte), offered, deferred and
  callable tools and `modelTools` at each step, the tool results with their
  `details`, the `pi.system` tool changes and the tool task endings are
  equal. The one declared difference is a thrown error's form: Pi shows
  `[error] <message>` and ends the tool task `failed`; native shows
  `[error (tool_error)] <message>` and ends it `completed`.

Run it over a verified reference
([reproduction](durable-reference.md#tool-search-comparison-de34e)); the
[work order](specs/2026-12-08-durable-de34-slices.md#de34e-acceptance)
lists every declared difference, including the Python spelling of code mode
discovery.

## Tool usage (DE45c-R2)

A tool may report the spend of its own execution (a model call it made) as
`ToolExecutionResult.usage`, Pi `AgentToolResult.usage`. The executor copies
it onto the `AgentToolResultMessage`; it is never sent to a provider and is
not counted as context. The durable tool task stores it with the result
(the outcome in the receipt and the `pi.tool-result` entry, canonical codec
V5) and, in the commit that appends the result, adds it to the
conversation's `pi.usage.tools` under the tool's name, as Pi durable's
`appendToolResult` does with `recordUsage`. Several results of one tool add
up, each counter stopping at `2**53 - 1` (Pi's `Number.MAX_SAFE_INTEGER`,
beyond which an integer sum is no longer guaranteed exact and the checkpoint
codec may refuse it) and each cost at the largest finite float; a result
without usage charges nothing. An `afterTool` hook replaces
it by returning an `AgentToolResultTransform` with `usage`; one without
keeps the result's, as Pi's `afterResult.usage ?? result.usage` does.
Session JSON and the automation event stream carry it as Pi's `usage`. A
fork's ledger starts empty.

An extension tool reports it as `ToolResult.usage`, an
`AgentMessageUsage` (DE45c-R5, Pi `AgentToolResult.usage`); the extension
tool port copies it onto the execution result, and any other value there,
a counter above `2**53 - 1` or a cost component above `2**53` dollars,
makes the result the error `extension tool error: invalid result usage`.
The ordinary loop's `tool_result` handlers see it as
`ToolResultEvent.usage` and replace it with `ToolResultTransform.usage`.

## Nested call usage (DE38b4)

A [nested call](#nested-keyed-calls-de24b) settles its execution usage the
way Pi durable's `settle` does: the usage its result holds after its
`afterTool` hooks is stored with the result in the caller's
`pi.tool.nested-call` document (the receipt's full fact) and, in the same
commit, added to the conversation's `pi.usage.tools` under the name the
call was made with (never a name the stored result claims), with the
bounds above. The result and the charge are
published together or not at all, and only once: a receipt stored before a
crash is published and charged when the call settles, a reattaching caller
reads the stored result without charging again, and a second settlement of
the same key is refused.

Each depth settles its own: a call two levels down is charged once under
its own name, and a calling tool's own result carries only the usage it
reported itself, so neither the caller's entry nor the chat (`models`)
bucket takes a nested call's spend. A failed call that reports usage is
charged; a result without usage (an interrupted call without a receipt)
charges nothing; a zero usage is a record of zeros. Nested receipts have
held the usage since DE45c-R2: one still waiting to settle when pipy is
upgraded is charged when it settles, while a nested result published
before the upgrade is not charged afterwards. The calling tool gets the usage as
`NestedToolResult.usage` (Pi `nestedResult.usage`), and the caller's live
slot for the call shows it in `NestedToolSummary.usage` (Pi
`summaryOf`). Codemode's hidden model children
(`pi_codemode__models_classify`, `pi_codemode__models_generate_images`,
DE38b5) are charged this way under those names.

The ordinary (non-durable) loop's nested result carries the usage too, but
that loop adds nothing to the calling tool's spend and keeps no ledger
(DEV-13 in the [MCP parity plan](specs/2026-10-12-mcp-parity-plan.md)).
See the [work order](specs/2026-12-09-durable-de38-slices.md#de38b4-decisions-2026-12-11).
