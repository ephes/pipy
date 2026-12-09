# DE24 — tool checkpoints, nested keyed calls and adapters

Target: Pi durable `v1.5.0` (`f9a26365568127461c47a07a37dcb42c140a3ac5`),
`packages/durable/src/harness/tool.ts` (the `call` and `execute` phases,
`afterHarnessResult`, `finalResult`, `startNestedCall`, `settle`,
`NestedCallDoc`), `packages/ai/src/utils/validation.ts`
(`validateToolArguments`), `packages/schema/src/coerce.ts`, and the tests
`harness-tool-hooks`, `harness-tools-recovery`, `harness-nested-tools`,
`harness-nested-tools-restart` and `tool-args-typebox`. Plan row
[DE24 / DE23](2026-10-19-durable-execution-plan.md#milestone-b-complete-scheduling-queues-policies-and-observation),
parity rows P15, P20, P21 and P23, which stay OPEN until the pinned
comparison closes them. Bridge rows U06, U45 and U49. Docs:
[Tools](../durable-tools.md), [Hooks](../durable-hooks.md).

Paths below are relative to `src/pipy_harness/native/durable/`.

| Slice | Scope | Status |
| --- | --- | --- |
| DE24a | Model-issued calls: the final-argument checkpoint (repair and `beforeTool` run in the `call` phase; recovery from a committed intent never runs them again and runs from the stored intent) and a Harness result keeps no structured output after `afterTool` (U45). | Implemented |
| DE24b | Nested keyed calls: a running durable tool calls another tool through `ToolContext.nested_tools`; each call is a `pi.tool` task (input `kind: "nested"`) owned by the caller, admitted under its key in the caller's `pi.tool.nested-call` document family, run by the caller's phase host, and its result stored in that document. Key reuse with another tool or other arguments is refused before any effect; an unsafe nested call interrupted after its intent settles a stored `interrupted` error that the caller receives, without running again. | Implemented |
| DE24c | Nested restart counting and abandonment (U06): a caller that ends without running again abandons its live nested calls (an unsafe caller's with `abortReason: "restart"`); a settling caller ends the calls a rerun did not make again; a crash counts the caller and its nested calls; a replay-safe caller reattaches by key. | Implemented |
| DE24d | Structured output against `output_schema` (Pi `structuredOutputError`, `finalResult`), nested result mapping (`structuredOutput`, diagnostics, no `control`), bounding after the hooks; nested usage has nothing to record natively. | Implemented |
| DE24e1 | Executable registry tools and execute-time resolution (Pi `resolveTool`): a registry tool may carry its own `ToolRegistration` (`executable_tool`, the adapter for any native `ToolPort`, which extension and MCP tools are); with an agent source the tool task resolves a model-issued call among the phase agent's offered tools and a nested call among its `callable` tools, recovery resolves again, and hooks see a nested call's `parent`. | Implemented |
| DE24e2a | The MCP and extension-loader mappings onto registry tools (exposure to `callers`/`deferred`, implementation and revision identity) and per-tool output limits. | Implemented |
| DE24e2b | Registry tools under a product catalog (product sessions with an agent source: catalog identity, public resume, recovery) and the Pi 1.5 comparison case over `harness-callers`, `tool-args-typebox` and `harness-structured-output`. The pi-schema coercion and error-text port (U49) stays its own later slice for both loops (coordinator decision, 2026-12-02). | Implemented |
| DE24e2c | Host wiring: the headless CLI, TUI and RPC hosts build an agent source from their MCP servers and extensions (`mcp_tool`, `extension_tool`), so their product sessions carry those tools. | Implemented |
| DE24e2d | Harness results (`tool_unavailable`, `invalid_arguments`, `blocked`, `aborted`) as Pi diagnostics: an empty output with a coded diagnostic, rendered for the model in a `<harness>` block and given to a nested caller with its code. Changes the stored output of every Harness result and the pinned fixtures. | Implemented |

## DE24a acceptance

`tests/durable/test_tool_checkpoints.py`:

- **`beforeTool` not rerun on execute recovery** (SQLite, a real process
  killed right after the intent commit, safe and unsafe). The child's
  `beforeTool` replaced the arguments with `{"x": 7}`; the stored intent
  holds exactly those final arguments (validated, not repaired again). On
  reopen a different `beforeTool` is selected: it does not run, the tool's
  `prepare_arguments` does not run again, a replay-safe call runs once with
  `{"x": 7}` and `afterTool` sees `{"x": 7}`; an unsafe call does not run
  and its `interrupted` result's `afterTool` sees `{"x": 7}`.
- **Harness results keep no structured output** (Memory and SQLite). An
  `afterTool` that turns a `blocked` or `invalid_arguments` result into a
  success with `structured_content` stores the success without it, also
  when that content is outside the durable JSON domain (the text and status
  change still apply). An `afterTool` that adds `structured_content` to the
  `interrupted` result of an unsafe call recovered after the intent
  (SQLite) leaves it an error result without the structured content. The
  structured content of an executed call's transformed result is kept.

The checkpoint cases pass on the code before DE24a: native already ran the
repair and `beforeTool` only in the `call` phase and stored the final
arguments in the intent (DE08, DE22b). They pin that contract for the
nested calls that follow. The structured-output cases fail without the
change (the hook's `{"a": 1}` was stored).

Already covered elsewhere and not repeated: the stored/current replay
intersection (`test_tool_sqlite.py`, stored × current safe/unsafe), the
definition, schema and workspace drift refusals (`test_tool_faults.py`,
`test_tool_interrupted_sdk.py`).

## DE24a review round 1

Sol found one Critical and two Warnings. The structured content was dropped
after the stored output was built, so a hook that converted a blocked
result and added an unstorable structured value (an integer beyond 2⁵³)
lost its whole change; it is now dropped before the build (case fails
without the fix). The docs overstated "runs once" (a crash before the
intent replays the `call` phase) and named only `interrupted` for
recovery; both are corrected.

## DE24a review round 2

Sol found that dropping the structured content as each hook returned (the
round-1 fix) hid it from later hooks, which Pi does not: a second hook that
renders the first hook's value stored the fallback text. Later hooks now see
it again; only the stored output is built without it, and a value that
cannot be detached for the next hook is not shown to it (both cases fail
without the fix). The recovery description now lists the branches in
order, including the restart limit before safe replay and `interrupted` for
revision or schema drift, and the scope row no longer says "once".

## DE24a review round 3 (last)

Two Criticals from the round-2 fix: a later hook could not read an earlier
hook's structured value the durable codec refuses (an integer beyond 2⁵³),
because the hand-over went through the storage codec; and the accepted
value was the hook's own object, which that hook could still change. Each
accepted value is now an owned plain-JSON copy, and handlers get a plain
JSON copy of it independent of the storage domain (both cases fail without
the fix). Two documentation Warnings were fixed: a stored `interrupted`
receipt is held while the task owns task records, and public resume also
requires the whole tool catalog to be unchanged. Per the brief this was the
last review round for the slice; these fixes are not re-reviewed.

## Not adapted in DE24a

- **Bounding after the hooks.** Pi bounds every settled result's output
  with the tool's output limits after `afterTool` and adds a `truncated`
  diagnostic. Native bounds only what the model sees, in the stored
  output's projection (DE13b), and a result without diagnostics
  (version 1 output) is projected whole. A hook that returns a very long
  text therefore reaches the model unbounded. Closing this changes the
  stored output version of every hook-shaped result and the pinned
  fixtures; it belongs with DE24d's result mapping.
- **`control` only on completion.** Native hooks cannot set a control
  (`AgentToolResultTransform` has no `terminate`), and a failed or
  interrupted ending already refuses one (`check_ending`).

## DE24b acceptance

`tests/durable/test_tool_nested.py` over Memory and SQLite, with a fixture
tool `caller` (replay-safe) that calls the fixture tools through
`context.nested_tools`:

- **Own task, result to the caller.** Two default-keyed calls become two
  `pi.tool` tasks owned by the caller (input `kind: "nested"`, call IDs
  `<call>/1` and `<call>/2`), each completing with `{"kind": "nested"}`.
  The transcript holds only the caller's result, which contains the nested
  results; the tool ran twice with its repaired arguments.
- **Key divergence before effect.** A key used again with the same tool and
  arguments returns the stored result without a second task or effect; the
  same key with other arguments or another tool raises
  `NestedCallRefused` in the calling tool before anything is admitted.
  Explicit keys that are empty, contain `/`, are `__proto__` or are a
  positive integer (the default keys) are refused.
- **Unavailable tool.** A call to a tool that is not registered (or not
  supported) settles `Tool missing is not available` without running.
- **Controls stay with the call.** A nested result's `terminate` does not
  reach the caller: the round continues to the next request.
- **Hooks.** `beforeTool` and `afterTool` run on the nested call (its ID
  `<call>/<key>`); a nested call `beforeTool` blocks gives the caller the
  blocked error and the tool never runs.
- **Interrupted nested call, repeated resume** (SQLite, real processes).
  A process is killed right after the unsafe nested call's intent, or in
  its effect. A second process (the caller reruns, replay-safe) recovers
  the nested call, which settles a stored `interrupted` error, and is
  killed right after that commit, before the caller settles. The third
  process reruns the caller, which reattaches to the key and receives the
  stored error; the nested tool's effect count never changes after the
  first process (0 or 1), and the run completes with one caller result.
- **Reattach to a settled call.** Killed right after the nested call
  settled, the rerun caller gets the stored result under the same key: one
  nested task, one effect.

Without the change the test file does not import (`tool_nested`).

### How it runs

`DurableNestedCalls.execute` (the tool's worker thread) commits the
admission on the caller's line: the caller's `pi.tool.nested-call`
document for the key, and the task, created by the caller. It then asks
the scheduler to run the task on the caller's phase host
(`_start_owned_drain(..., nested=True)`; the caller keeps the sequential
slot, as for owned abort cleanup) and waits for its terminal record. The
nested task's settle commit writes `{"taskId", "output"}` (the stored
native tool output) into the caller's document; the caller reads it and
gets a `NestedToolResult` built from its projection. After a restart the
main drain may also run a pending nested call before its caller. The
graph fences accept a tool task that owns only its own nested calls
(`tool_graph.nested_call`, `_foreign_work`), and a nested call is checked
against its caller instead of a generation round.

## Not adapted in DE24b

- **Abort and abandonment.** A caller aborted while a nested call runs,
  nested calls left running when the calling tool returns (from another
  thread), a replay-unsafe caller's unfinished nested calls after a
  restart (Pi `abandonOnRestart`; native holds such a caller
  `incompatible`) and the per-call `signal` are not adapted; `signal` and
  `on_update` are accepted and ignored. DE24c (restart counting, U06) and
  DE25 (nested abandonment).
- **Result mapping.** The caller gets the nested call's projected content,
  details and structured content; Pi's `structuredOutput` rules
  (schema-less output as the value, schema errors as error results) and
  the `invalid_structured_output` diagnostic are DE24d. Native tool
  results carry no usage, so "nested usage once" has nothing to record yet.
- **Callable set.** A nested call resolves among the tool task's supported
  registrations, not the agent's `callable` tools (registry `callers`);
  DE24e. The hook call has no `parent` field.
- **Presentation.** No `pi.live` nested slots (native has no `pi.live`).
- **Consequences until DE24c/DE25** (found in review, documented rather
  than fixed, since they need nested abort):
  - A replay-safe caller whose rerun does not call an earlier key again
    settles while that nested task stays live with a terminal owner; it
    never runs again (inspection shows it pending).
  - A replay-unsafe caller cut off during a nested call is held
    `incompatible` (it owns live work and would end interrupted); its run
    stays waiting until the conversation is aborted.
  - A thread the tool started can still admit a nested call after the
    tool returned and before its caller settles; nothing waits for it.

## DE24b review round 1

Sol refused the slice twice with a provider policy error (`cyber_policy`);
the Opus review harness produced no output on this host (the `claude` CLI
hangs headless), so a fresh Opus reviewer read the diff instead. It found
three Warnings and three Suggestions. Fixed: a held nested call (blocked
`incompatible`, for example an unsafe nested caller that owns a live call
after a crash) stalled the whole scheduler, because its caller kept the
sequential slot while waiting; the caller now gets an error result
("is held and cannot run"; no operator action releases a nested hold yet, only aborting the conversation) and the held call stays inspectable (the case
fails without the fix). A nested call is now checked against its caller's
index (its `parentCallId` and the caller's document for the key) before it
runs, not only when it settles. The other two Warnings and the remaining
Suggestion are the consequences listed above. The `_store_nested`
docstring no longer claims a caller is never terminal before its nested
calls.

## DE24b review round 2

A fresh Opus reviewer re-read the delta: CLEAN. Its suggestion to drop the
hint that a nested hold can be resolved was taken; two others remain open:
a case for the pre-effect index check, and treating a malformed `blocked`
row (one `blocked_record` does not recognise) as held too.

## DE24c acceptance

`tests/durable/test_tool_nested_restart.py` (SQLite, real processes killed
with SIGKILL; a restart needs a reopened store, so Memory has no case) and
the updated DE24b case in `tests/durable/test_tool_nested.py`:

- **Abandoned calls of an unsafe caller.** Killed right after the nested
  call's admission (`call` phase) or in its effect; the nested tool is
  replay-safe, so only the abandonment keeps it from running again. On
  reopen the caller does not rerun, the nested call ends
  `abortReason: "restart"` with `{"status": "aborted"}` or
  `{"status": "aborted", "reason": "interrupted"}`, the effect count does
  not change, the model sees the caller's `interrupted` error and the run
  completes.
- **A rerun that does not make a call again.** A replay-safe caller's first
  attempt calls key `slow` and is killed in its effect; the rerun makes no
  call and settles, ending that call (aborted, no `abortReason`); one
  effect.
- **Restart counting (U06).** Restart limit 2, replay-safe caller and
  nested call, killed twice in the nested effect. Both tasks carry
  `restarts: 1` after the second cut; on reopen the caller is at the limit,
  ends its nested call and stores its `restart_limit` result, which the
  model sees; two effects.
- **Nested caller** (`test_an_unsafe_nested_caller_abandons_its_own_nested_call`,
  replacing the DE24b held case): caller (safe) → inner (unsafe) → keyed,
  cut in keyed's intent. inner abandons keyed and ends `interrupted`
  instead of being held; the run completes; no effect.

All four fail without the change (the caller is held, the generation never
completes, or the left call stays pending).

### How it runs

`tool_nested.end_nested` runs in the caller's own commit: in the `execute`
recovery commit before an `interrupted` or `restart_limit` ending (with
`restart=True`), and in the `settle` commit (with `restart=False`). It
builds each live nested call's terminal state with `settle_aborted_tool`
(deepest first) before writing any, and refuses to end anything when the
caller owns other work (then the caller is held as before).
`tool_graph.nested_call` accepts a nested call only while its caller is
`running`, so the main drain no longer runs a nested call before its
caller after a restart. `DurableNestedCalls.join` waits for calls a tool
thread still has under way before the caller stores its result. A failed
model-issued tool result may now own ended nested calls
(`tool_graph._child_result_id`).

## Not adapted in DE24c

- No `abandonOnRestart` flag on nested tasks; no stored result (and no
  `aborted`/`abandoned` code) for an ended call without a receipt.
- A caller aborted while a nested call runs, the per-call `signal`, and the
  read-only recovery and adjudication paths (`tool_recovery.committed`,
  `adjudication_policy`), which still refuse a tool that owns ended nested
  calls (DE25).

## DE24c review round 1

The Opus review harness (`claude-review-loop`, Opus 5.5, effort high) ran
on atlas: CLEAN, no findings. Its attempt to run pytest was refused by its
permission mode, so the review read the code only.

## DE24d acceptance

`tests/durable/test_tool_structured.py` over Memory and SQLite, with
fixture tools that declare or omit an `output_schema` and return a
matching, wrong or missing value:

- **Model-issued calls** keep a matching value; a value of a schema-less
  tool, a value that does not match (`n: ...`) and a missing value on
  success are dropped from the stored outcome and reported to the agent
  source's sink; the model's text and the error flag do not change; an
  error result without a value is not reported.
- **Nested calls** (one caller calls every fixture tool): a schema-less
  tool's value is its output text, also when it returned a value of its
  own, which makes the result an error with `invalid_structured_output`; a
  wrong or missing value gives an error with that diagnostic and no value;
  a schema tool's error without a value carries `[error (tool_error)]` with
  its text; nothing is reported to the host.
- **Bounding after the hooks.** An `afterTool` hook that returns 3000 lines
  is stored whole as version 2, and the model sees the tail with
  `[tool output truncated]`.

Ten of the sixteen cases fail without the change (the six unchanged
behaviours pass). The `Keyed` and `KeyedTool` fixture tools returned
`structured_content=None` (a JSON null) without a schema, which now breaks
the contract; they return none, which changes their stored receipts (no
structured content). `RichTool` (the exact-receipt cases) now declares
`{"type": ["object", "null"]}`, so its `null` and object values are kept,
and the DE24a case where a hook adds a value to an executed result uses a
tool with an object schema. `tool_structured.py` joins the pinned module
closures, and the manifests are rehashed.

## Not adapted in DE24d

- A Harness result that a hook turns into a nested success gets no output
  value (Pi `afterHarnessResult`), and the report names no extension.
- Schema error wording is the stdlib validator's, not pi-schema's (the U49
  slice for both loops).
- A schema-less nested result with blocks gets its block texts unbounded as
  the value (Pi bounds the whole content).
- Native tool results carry no usage, so nested usage has nothing to
  record (DE25).

## DE24e scope

DE24e was split (worker run 2026-12-07): DE24e1 lands execute-time
resolution and executable registry tools; DE24e2 takes what is left.
From the pin:

- **Resolution.** Pi `resolveTool` finds the called tool among the phase
  agent's `tools` (model-issued call) or `callable` tools (nested call); a
  tool that does not resolve settles `tool_unavailable` through
  `afterTool`. `execute` recovery resolves again and reruns only when the
  stored and the current replay policy are both `safe`. Hook calls of a
  nested call carry `parent: {taskId, callId}`
  (`harness-nested-tools`, `harness-tool-hooks`).
- **Adapters.** Pi registry tools are executable (`ToolRegistration.execute`);
  MCP tools are ordinary registrations an extension installs, typically
  `callers: ["tools"]` behind code mode or `deferred` (`types.ts`,
  `tool-search`). Native extension and MCP tools are `ToolPort`s.
- **pi-schema coercion and error wording (U49)** stay their own later slice
  for both loops (coordinator decision, 2026-12-02): `coerce.ts`'s three
  passes and `validation.ts`'s `Validation failed for tool "<name>":` text.
  The DE24d structured-output check then uses the same validator.

## DE24e1 decisions

Decided by the worker (2026-12-07):

1. **Executable registry tools.** `DurableTool` takes an optional
   `registration` (a `ToolRegistration`: port, implementation, revision,
   replay). `executable_tool(registration, callers=..., deferred=...)`
   builds one from a native `ToolPort` registration and is the adapter for
   extension and MCP tool ports. A declaration-only `DurableTool` (the DE21c
   form) keeps running the construction-time registration of its name,
   when that registration's model declaration equals the registry tool's.
2. **Resolution needs an agent source.** On a scheduler with an agent
   source the tool task resolves the call against the agent its phase
   resolves for its hooks (one `pi.agent` read and one registry snapshot
   per phase): a model-issued call among `agent.tools`, a nested call among
   `agent.callable`. A tool not listed there settles `tool_unavailable`
   (Pi). A listed tool without anything executable (no own registration,
   no matching supported construction registration) keeps the native
   rules: a model-issued call is held `incompatible`, a nested call settles
   `tool_unavailable`. Without an agent source nothing changes.
3. **The seed stays the model's authority** (DE21c): the model is offered a
   registry tool only when the generation's seed authorizes its
   declaration, and a model-issued call is still checked against its
   request snapshot. Nested calls are not limited by the seed, as in Pi.
4. **Recovery resolves again.** The `execute` phase decides replay against
   the registration it resolves now (its descriptor: implementation,
   revision, schema, replay); a tool that no longer resolves, or whose
   descriptor changed, ends `interrupted`. The read-only predictions
   (`tool_recovery.committed`, adjudication) still read the
   construction-time catalog, so they may predict `interrupted` for a
   registry tool that resumes and replays.
5. **Registry tools are captured per phase**, so a reinstall applies from
   the next phase; the intent's descriptor keeps recovery honest.
6. **Product catalogs bind construction tools only.** A tool task with a
   recovery catalog (headless CLI, product sessions) does not run a
   registry tool's own registration (DE24e2; DE24e2b adds them to the
   product catalog instead, see its decisions).
7. `ToolContext.nested_tools.tools()` lists the agent's callable tools
   that resolve to something executable, in agent order.

## DE24e1 acceptance

`tests/durable/test_tool_adapters.py`, Memory and SQLite unless noted.
Every tool below is a registry tool built with `executable_tool`; the
tool task's construction-time registrations hold none of them:

- **A registry tool runs.** A model-issued call to a registry tool the seed
  authorizes runs it once with its repaired arguments; its result is in the
  transcript.
- **Callers** (Pi `harness-callers`). With `script` (`callers` model),
  `hidden` (tools) and `both`, the model is offered `script`, `both` and
  `probe`; `probe`'s nested calls get `tool_unavailable` for `script` and
  results from `hidden` and `both`. `probe` sees `hidden`, `both` and
  `probe` in `nested_tools.tools()`.
- **Enabled tools.** `tools: {remove: [bash]}` makes a nested call to `bash`
  `tool_unavailable`; `modelTools: [probe]` leaves `read` callable by tools.
- **`parent` on hook calls.** `beforeTool` and `afterTool` of a nested
  call see `parent` with the caller's task ID and call ID; a model-issued
  call's hooks see `None`.
- **Declaration-only registry tools** still run their construction-time
  registration (the DE24b hook case, whose registry now lists the nested
  fixture tools); one whose declaration differs settles
  `tool_unavailable` for a nested call.
- **Recovery after the intent** (SQLite, a real process SIGKILLed right
  after the intent commit). On reopen a `safe` registry tool runs again
  from the registry (one effect); an `unsafe` one ends `interrupted`
  without running; a `safe` one whose registry now has revision `2`, or
  that is no longer installed, ends `interrupted` without running.

All fourteen cases fail without the change, shown both with the module
missing (import error) and with resolution through the agent and `parent`
switched off: the model-issued call is held `incompatible`, the nested
call resolves among the construction-time registrations (so a
declaration-only tool with another declaration still runs), and the hooks
see no `parent`.

### How it runs

`hooks.phase_hooks` keeps the resolved agent on the `HookRunner`
(`agent`), so the tool task resolves against the same `pi.agent` read and
registry snapshot its hooks use. `tool_resolution.resolve` returns the
registration, `UNAVAILABLE` (not listed) or `None` (nothing executable);
`current_support` builds the support descriptor `tool_recovery.classify`
compares in the `execute` recovery commit from the resolved registration
alone, and the replay runs that registration. `callable_infos` is what
`nested_tools.tools()` lists. The DE24b hook case's registry now lists the
nested fixture tools as declaration-only `DurableTool`s, because nested
calls resolve among `callable`.

## DE24e1 review round 1

The Opus review harness (`claude-review-loop`, Opus 5.5, effort high,
baseline `6799a4a1`) read the slice on studio: CLEAN, no findings. Two of
its shell commands were refused by its permission mode; it read the code
otherwise.

## DE24e2 scope

Split (worker run 2026-12-07): DE24e2a lands the first two items and the
output limits; the product catalog item and the comparison case are
DE24e2b.

- MCP tools: `McpToolPort` exposure `deferred` to a deferred registry tool,
  `hidden` to `callers: ("tools",)` (native durable support refuses
  `hidden` and `codemode` exposure today), implementation `mcp.<server>.<tool>`
  and a revision derived from the server's declaration.
- Tools pipy extensions register (`extension_loader`) as registry tools.
- Registry tools under a product recovery catalog (headless CLI, product
  sessions): catalog identity, public resume.
- Per-tool output limits (Pi `outputLimits`) when bounding a result.
- The Pi 1.5 comparison case over `harness-callers`, `tool-args-typebox`
  and `harness-structured-output`.

## DE24d review round 1

The Opus review harness found one Warning and one Suggestion. Fixed: the
Harness's `invalid_structured_output` or `tool_error` diagnostic was sized
against the whole 256-character reserve, although a retained-output
truncation diagnostic may already use part of it, so a tool whose own
diagnostics filled their budget made the stored output refuse
(`progress_capacity`); it is now shortened to the room left (the case
fails without the fix). The Suggestion (block texts of a schema-less
nested value are not bounded) is documented instead.

## DE24d review round 2

The Opus review harness re-read the delta: CLEAN.

## DE24d follow-up: deep structured output

A value nested deeper than the recursion limit under a recursive
`output_schema` raised `RecursionError` out of `contract_error` and failed
the tool task. It is now a contract error (`root: nested too deeply`), as
for the ordinary loop's argument validator; model-issued and nested cases
on Memory and SQLite fail without the fix.

## DE24e2a decisions

Decided by the worker (2026-12-07):

1. **Exposure mapping.** `tool_adapters.mcp_tool` and `extension_tool`
   map `direct` to a tool both callers may call, `model-only` to
   `callers=("model",)`, `codemode` to `callers=("tools",)` (Pi: tools
   behind code mode), `deferred` to `deferred=True`, and `hidden` to no
   registry tool. This deviates from the scope note above (`hidden` to
   `callers: ("tools",)`): in pipy an MCP `hidden` tool is "registered, and
   cannot be called" (docs/mcp.md), and an extension's `hidden` withdraws
   the tool; `codemode` is the exposure scripts reach.
2. **The MCP exposure comes from the configuration.** `McpToolPort`'s
   declaration reads `codemode` as `deferred`, so `mcp_tool` takes the MCP
   exposure (`get_mcp_tool_exposure`) and falls back to the declared one.
   `McpToolPort` itself is unchanged (its file is pinned by the tool-details
   ABI inventory).
3. **Identity.** Implementation `mcp.<server>.<tool>` and
   `extension.<extension>.<tool>`; revision `sha256:` of the description,
   input and output schema (not annotations), overridable by the host.
   `replay` defaults to `unsafe` (annotations are hints, DE08).
4. **Declaration.** The registry tool runs a port whose declaration is the
   original with `direct` exposure: reachability lives in `callers` and
   `deferred`, and the durable capture refuses `hidden`/`codemode`
   declarations. Tools with `reaches_tools` or `prepare_loadout` stay
   unsupported.
5. **Output limits** are a `ToolRegistration` field (`OutputLimits`), not
   part of the descriptor recovery compares. They may only lower the native
   bound (the progress and diagnostic budgets are sized to it); an unset
   field keeps native's value, including `retain="tail"` (Pi's default is
   `head`, a declared raw difference since DE13b). A registration with
   limits stores version 2 output with `limits`; the projection, the nested
   result and the schema-less nested value use them. Limits equal to the
   native bound store nothing, so defaults and pinned fixtures are
   unchanged.

## DE24e2a acceptance

`tests/durable/test_tool_mcp_extension.py` (Memory and SQLite unless
noted), every tool built by the adapters with no construction-time
registration:

- **An MCP tool runs** through a stand-in server connection (one effect),
  with implementation `mcp.srv.echo`, a declaration-digest revision and
  `unsafe` replay.
- **MCP exposures.** Ports built with their real exposure: the model is
  offered the `direct` tool and the probe; the probe's nested calls reach
  `direct`, `codemode` and `deferred`, and `hidden` is `tool_unavailable`
  (no registry tool); without the configured exposure `codemode` reads as
  `deferred`.
- **Extension exposures.** Real extension ports
  (`build_projected_extension_tool_port`): the model is offered `direct`,
  `model_only` and the probe; the probe (`ctx.tools`, `ctx.execute_tool`)
  reaches `direct`, `codemode` and `deferred`; `model_only` and `hidden` are
  unavailable. Fails without the exposure rewrite (the `codemode` port is
  refused as unsupported).
- **Recovery after the intent** (SQLite, SIGKILL right after the intent
  commit): a `safe` MCP tool runs again once, an `unsafe` one ends
  `interrupted` without an effect, and a `safe` one the server redeclared
  (other description, so another revision) ends `interrupted`.

`tests/durable/test_tool_output_limits.py` (Memory and SQLite): head, tail
and byte limits bound the model's text and store the full text as version 2
with `limits`; the bound holds after a SQLite reopen; a nested caller reads
the bounded text; limits equal to the defaults store version 1; limits above
the native bound, zero, a bool or another `retain` are refused. Nine of the
sixteen cases fail with the limits not passed to the stored output (the
others are the unchanged-default and validation cases); the adapter cases
fail without the module (import error).

## Not adapted in DE24e2a

- The reported-output window while a tool runs (`RETAINED_OUTPUT`) and
  Harness results (`blocked`, `invalid_arguments`, `interrupted`,
  `restart_limit`) keep the native bound; Pi bounds them with the resolved
  tool's limits. A failed tool's result (`tool_error`) is built from that
  retained window, so its limits apply to the native tail: with
  `retain="head"` the model sees the head of that tail.
- Pi's `truncated` diagnostic stays native's `[tool output truncated]`
  notice; head truncation keeps whole lines (`truncate_head`).
- No host wiring: the product sessions and the headless CLI still bind
  construction-time tools only (DE24e2b adds registry tools to product
  catalogs; the CLI host wiring is DE24e2c).

## DE24e2a review round 1

The Opus review harness (`claude-review-loop`, Opus 5.5, effort high,
baseline `a37c72c8`) found no Critical or Warning, two Suggestions, both
taken: the reopen case now projects the reopened stored fact again without
a registration, and the docs say that a failed tool's limits apply to the
retained tail window. Two of its shell commands were refused by its
permission mode.

## DE24e2b decisions

Decided by the worker (2026-12-07):

1. **Registry tools join the product catalog.** A product session created
   or opened with an agent source captures its tool catalog from the given
   registrations (or the built-in ones) and then the registration of each
   executable registry tool of the agent's registry whose name is not taken
   yet, in registry order (`tool_resolution.catalog_registrations`). The
   header's catalog identity therefore covers each registry tool's
   implementation, revision, replay and schema, and the existing product
   rules apply unchanged: the seed offers only catalog tools, a fresh run
   under a changed catalog is refused (`incompatible`), and recovery under
   a narrowed catalog settles a changed tool `interrupted` without running.
2. **Construction-time registrations keep their name.** A registry tool
   whose name the given registrations already hold does not replace it; it
   runs only if it describes the same tool (decision 3), so a conflicting
   one is held (model) or unavailable (nested).
3. **The catalog-bound tool task runs what it captured.** With a product
   recovery catalog a registry tool with its own registration resolves to
   the catalog's registration of its name when the two have the same model
   declaration, descriptor (implementation, revision, schema, replay) and
   output limits; otherwise to nothing executable. A registry reinstalled
   with another revision while the session is open is therefore not run
   until the session is opened again (and then the catalog changed).
4. **Captured at create and open.** An extension installed later is not in
   the catalog until the next open; registrations the tool task cannot
   capture are left out (the registry tool has nothing executable).
5. **The headless CLI has no agent source.** It builds no MCP servers or
   extensions on the durable path, so its catalog is unchanged; building
   one from the host's MCP servers and extensions is DE24e2c (host wiring),
   for the CLI, TUI and RPC alike. Defaults are unchanged: without an agent
   source a product catalog is exactly the given or built-in registrations.
6. **Comparison.** Native runs Pi's scenarios with executable registry
   tools at scheduler level on Memory and SQLite (product sessions are
   SQLite only, so the product cases are SQLite). A TypeBox-shaped schema
   (`~kind`, `~optional` keys) is declared with `schema_mode="foreign"`, as
   native declares MCP schemas; the strict mode refuses unknown keys.

## DE24e2b acceptance

`tests/durable/test_product_registry_tools.py` (SQLite, real product
sessions with an agent source and no construction-time tools):

- **A registry MCP tool runs** under a product catalog, once; the stored
  header's catalog row names `mcp.srv.echo`, its digest revision and
  `unsafe` replay.
- **Exposures under a product catalog** (`harness-callers`): the probe's
  nested calls reach `direct`, `codemode` and `deferred` MCP tools, `hidden`
  is no tool and `tool_unavailable`; `nested_tools.tools()` lists them.
- **Construction-time names win**: a registry tool with another
  implementation under a taken name does not replace the catalog's, and
  the model-issued call is held (passes on the old code too; it guards
  decision 2).
- **Catalog identity**: reopening with the server's tool redeclared refuses
  a fresh run (`incompatible`); reopening with the same declaration runs it.
- **SIGKILL right after the intent commit**, reopened with the agent: a
  `safe` registry tool runs again once, an `unsafe` one and a `safe` one
  the server redeclared settle `interrupted` without an effect.

Six of the seven cases fail without the change (the model is not offered
the registry tool, and the catalog-bound task never ran one).

`tests/durable/test_tool_callers_structured.py` (Memory and SQLite, the
SQLite transcript read again after a reopen) compares native with the Pi
capture `tests/fixtures/durable/tool-callers-structured.expected.json` of
`scripts/durable_reference/cases/tool-callers-structured.mts` (Pi runs it on
MemoryStorage and Node SQLite with a reopen; both give the same
observation). Scenarios: `callers` (model, tools and both), `enabled`
(`tools: {remove: [bash]}` with `modelTools`), `unoffered` (a model-issued
call of a tool not offered), the nested structured-output cases (schema-less
text and empty output, a validated value, a wrong, missing and undeclared
value, error results with and without a schema or value, output limits,
an absent tool), the model's view of a value, a broken value (host report)
and a failed schema tool, and a TypeBox-shaped schema reached by the model
and by a caller (the arguments `execute` gets; missing `tags` is
`invalid_arguments`). Declared differences, each masking one exact pair:

- A Harness result (`tool_unavailable`, `invalid_arguments`) gives a nested
  caller no diagnostic code, and the model reads its text without Pi's
  `<harness>` block (DE24e2d). Since DE24e2d only the rendered code remains
  declared: `[error (tool_unavailable)]` against Pi's `[error]`.
- Schema error wording (`expected number` against pi-schema's `expected
  number, got string`, U49).
- Head truncation keeps whole lines without the separator (`a` against
  `a\n`) and native's truncation notice has no `truncated` code (DE24e2a).

A fixture edit (`hidden ran!`) fails both cases, and so does a product
mutation that resolves nested calls among the model's tools.

The reference ran on Node 26.14.0 (the pinned 26.13.0 is not installed on
the worker host); the same snapshot reproduced the existing
`registry-agent-reopen` capture byte for byte.

Reproduce from the pipy root, with `snapshot` the verified Pi 1.5.0
snapshot ([reference runner](../durable-reference.md#reproduction)):

```sh
cp scripts/durable_reference/cases/tool-callers-structured.mts "$snapshot/"
(cd "$snapshot" && node --import ./packages/coding-agent/src/experimental/source-resolver.ts \
  tool-callers-structured.mts) > "$snapshot/tool-callers-structured.json"
diff -u tests/fixtures/durable/tool-callers-structured.expected.json \
  "$snapshot/tool-callers-structured.json"
uv run pytest -q tests/durable/test_tool_callers_structured.py \
  tests/durable/test_product_registry_tools.py
```

## Not adapted in DE24e2b

- Host wiring of MCP servers and extensions into the headless CLI, TUI and
  RPC durable hosts (DE24e2c, since implemented).
- Harness results as Pi diagnostics (DE24e2d, since implemented).
- The read-only predictions (inspection, adjudication) read the product
  catalog, which now holds the registry tools, so they predict as for any
  catalog tool.

## DE24e2b review round 1

The Opus review harness (`claude-review-loop`, Opus 5.5, effort high,
baseline `a0b9785a`) read the slice on atlas: CLEAN, no findings. One of
its shell commands failed or was refused; it read the code otherwise.

## DE24e2c decisions

Decided by the worker (2026-12-07):

1. **One host constructor.** `durable_host_agent.open_host_agent(workspace,
   settings)` builds the agent source for all three hosts; `durable_cli.
   open_agent(command)` reads the workspace settings as `build_profile` does
   (global, plus the project's under saved or default trust) and returns an
   empty host for `--no-tools`. Only profiled commands load it: a resume
   without a profile (passive reopening) loads nothing.
2. **As an ordinary session loads them.** Extensions are discovered with the
   settings' patterns, package roots and project trust and activated with
   the built-in tool names reserved. MCP runs while the `mcp` built-in
   extension is on and no extension owns `/mcp`; the servers are those of
   `mcp.json` and the ones extensions registered, the credentials, log and
   provider tokens the defaults of the config home, and the host waits for
   the startup attempts (`McpOptions.startup_wait_seconds`, 10 s).
3. **Registry layout.** One registry extension per pipy extension with its
   tools (`extension_tool`), then one `mcp` extension with the MCP tools
   (`mcp_tool` with the exposure of the server's configuration, so
   `codemode` is not read as `deferred`). A name an earlier tool has is
   left out (extension tools before MCP tools), and the product catalog
   keeps construction-time names (DE24e2b). MCP resource tools are left out:
   they are not `McpToolPort`s.
4. **Only tools.** The durable hosts do not take the extensions' commands,
   hooks, providers, renderers or UI; an extension tool's port has no UI,
   and extension flags keep their defaults. Activation and MCP diagnostics
   and a tool's `ctx.ui.notify` are one line each: `pipy: <line>` on stderr
   (headless), on the RPC's error stream, and a transcript notice in the TUI
   (stderr is the terminal it paints on).
5. **Lifetime.** The host owns the MCP manager and the activated extensions
   and closes them after the product session closed: the CLI after its
   cleanup, the TUI in `_disconnect`, the RPC after the server returned. A
   failure while opening closes what was opened.
6. **Captured at create and open** (DE24e2b decision 4): a server that
   connects after the startup wait, or a tool added later, joins at the
   next open, where it changes the catalog.

## DE24e2c acceptance

`tests/durable/test_host_agent.py` (SQLite; a fake stdio MCP server as a
real child process and a global extension file, under a private HOME and
config):

- **Headless start** offers the extension tool and the `direct` MCP tool
  (the `codemode` one is in the catalog but not offered), runs each once,
  stores `extension.greet.greet` and `mcp.srv.echo`, and stops the server.
- **Headless resume** under the same servers reopens without running again.
- **`--no-tools`** starts no server and activates no extension;
  **`-builtin:mcp`** starts no server but binds the extension tool.
- **The constructor** maps exposures (`deferred`, `codemode`) and closes
  idempotently.
- **RPC** runs both tools and writes the extension's notification to its
  error stream; a reopen with the same server runs a prompt, and
  one after the server redeclared its tool refuses the run (`incompatible`)
  before any provider call.
- **TUI** in a real PTY runs both tools, shows the extension's
  notification as a notice (no raw stderr line on the screen) and stops the
  server on disconnect.
- **SIGKILL right after the MCP tool's intent** in `pipy durable start`,
  then a headless resume: the call settles `interrupted` and the server
  never receives it.

Seven of the nine cases fail with the hosts unchanged (the no-tools and
constructor cases pass there: the first guards the opt-out, the second
needs only the new module).

## Not adapted in DE24e2c

- Extension commands, hooks, providers, UI and command-line flags in the
  durable hosts; `get_commands` stays empty in the RPC.
- MCP tools published after the startup wait, `/mcp` changes and resource
  tools.
- Interactive MCP sign-in: a server that needs one is not connected.

## DE24e2c review round 1

The Opus review harness (`claude-review-loop`, Opus 5.5, effort high,
baseline `fff405a8`) found one Warning and one Suggestion, both taken: the
host's diagnostics and extension notifications went to stderr, which in the
TUI is the painted terminal (now transcript notices), and the RPC now
writes them to its `error_stream`. The TUI and RPC cases fail without the
routing.

## DE24e2c review round 2

The Opus review harness re-read the delta (baseline the round-1 state):
CLEAN, no findings. One of its shell commands failed or was refused.

## DE24e2d decisions

Decided by the worker (2026-12-09), against Pi durable 1.5.0 `tool.ts`
(`harnessError`, `afterHarnessResult`, `nestedResult`, `appendToolResult`,
the tool `abort` handler) and `generation.ts` (`abort`):

1. **Pi's shape.** A `tool_unavailable`, `invalid_arguments` or `blocked`
   result of the tool task's `call` phase stores version 2 output with an
   empty outcome text and one diagnostic `{"severity": "error", "message",
   "code"}`, built after `afterTool` (`tool_execution._reject`). The
   messages are Pi's (`Tool <name> is not available`, `Tool call blocked:
   <reason>`, `Tool <name> was aborted`); `invalid_arguments` keeps the
   native validator's message until U49.
2. **The code stays rendered.** The model reads `<harness>\n[error
   (<code>)] <message>\n</harness>`, Pi `[error] <message>`. Native has
   rendered every diagnostic with its code since DE13b (`tool_error`,
   `truncated`, `exit_code`, `invalid_structured_output`), and a nested
   caller reads the code from the projected text: `NestedToolResult` has no
   diagnostics list, and adding one changes the tool ABI the details
   inventory pins. Rendering only Harness diagnostics without the code would
   split one rendering in two. The comparison declares this one difference
   (`/unoffered/model/0/text`); the four nested-code declarations are gone.
3. **Hooks.** `afterTool` sees Pi's result: no output. `ToolHookCall` gains
   `message`, the diagnostic's message (Pi's hooks read it from
   `result.diagnostics`), beside the existing `code`. The diagnostic stays
   while every accepted hook leaves the result an error (a hook's text
   comes first, then the block) and is dropped for good once a hook turns
   it into a success (a later hook's error is that hook's own); the hooks
   after that success get no `message`, while `code` keeps naming who
   wrote the result (the DE22b contract, which also drops the hooks'
   structured output):
   native hooks cannot change diagnostics, and an error code on a success
   would tell a nested caller two things. This matches a Pi hook that
   returns a new success result; one that spreads the old result keeps it.
4. **Budget.** The message may use a whole diagnostic's budget
   (`DIAGNOSTIC_CHARACTERS` with its code); a longer one (a 16,384-character
   block reason) is shortened with `…`. Pi does not shorten it; the stored
   output's diagnostic budget requires it.
5. **Details.** A blocked result no longer carries `{"code": "blocked"}`
   (Pi has no details; nothing read them). The results the generation
   writes itself keep `details: {"code": ...}`: the round's checks
   (`tool_graph`) know the unoffered result by them, and the model does not
   read details.
6. **`aborted`.** The generation's abort closure writes Pi's `aborted` and
   `tool_unavailable` results as `<harness>` blocks for calls never
   started, and `aborted` for a started call whose task ended `aborted`
   without a result and could not have run (`tool_rounds.ended_result`,
   Pi's tool `abort` handler). One that may have run keeps native's
   `interrupted` text, other endings `Tool call ended without a result`. A
   nested call's `aborted` result already had Pi's shape (DE25d).
7. **No migration.** Results stored before DE24e2d keep their text; it is
   what the model saw, and stored version 1 output still reads.
8. **Fixtures.** No pinned expected capture holds a native Harness result
   (the Pi capture `tool-callers-structured.expected.json` is unchanged),
   and `coverage.json` pins no DE24e2d row, so it is unchanged. The source
   edits change the module closures of all 19 phase manifests
   (`canonical-checkpoint-v1`, `completed-projection-v1`, `generation-v1`,
   `headless-cli-v1`, `inspection-v1`, `interrupted-tool-continuation-v1`,
   `normal-details-v1`, `product-session-v1`, `restart-policy-live-v1`,
   `retained-tool-reporting-v1`, `task-definition-publication-idle-v1`,
   `task-migration-cold-v1`, `task-ordinary-owned-live-v1`,
   `task-orphan-failed-migration-v1`, `task-orphan-missing-definition-v1`,
   `task-orphan-missing-migration-v1`, `task-orphan-task-too-old-v1`,
   `task-runtime-v1`, `tool-execution-v1`), which are rehashed, and the
   tool-details inventory's digest of `generation.py`, refreshed with a
   disposition note.
9. **Stored carrier and the completed projection** (decided after the
   batch gate, 2026-12-09). Version 2 output makes a version 2 receipt,
   so the tool-result entry of a call-phase Harness result carries
   `nativeToolReceipt` instead of the version 1 carrier (`nativeToolOutput`,
   `call`, `key`), as every other version 2 result already did (DE24d,
   DE13b). The completed projection publishes the receipt's
   `nativeToolOutput` as `CompletedMessage.tool_output` (an empty output
   with the coded diagnostic), never the receipt itself; before DE24e2d a
   Harness result's version 1 output was published the same way. That is
   Pi's: `appendToolResult` stores the `harnessError` output, with its
   diagnostics, on the result entry readers see. The projection is right;
   `test_completed_projection.py` read only the version 1 carrier and
   expected no tool output for such an entry, so its expectation changes.
   The generation's abort closure writes its `aborted` and
   `tool_unavailable` results without a receipt (decision 6), so they have
   no `tool_output`.
10. **A message longer than a result holds** (review after the rebase). A
   tool's `prepare_arguments` may raise a `ToolArgumentError` longer than
   `AgentToolResultMessage.CONTENT_MAX_LENGTH`; building the error result
   raised and faulted the tool task, leaving the generation waiting. The
   `call` phase now validates with `tool_structured.HarnessExecutor`, whose
   error results are shortened to the diagnostic budget before they are
   built (Pi takes a message of any length; the diagnostic budget then
   applies as for a long block reason).

## DE24e2d acceptance

`tests/durable/test_tool_harness_results.py` (Memory and SQLite, the SQLite
transcript and stored output read again after a reopen):

- **Blocked**: the entry's text is the `<harness>` block, the stored output
  version 2 with an empty text and the `blocked` diagnostic, the provider
  request carries the block, `afterTool` sees no output, `code` and
  `message`, no details; the tool never ran.
- **Invalid arguments** and an **unoffered call** (`tool_unavailable`):
  the same shape, the next request carries the block.
- **Hooks**: a hook's text keeps the diagnostic after it; a hook that makes
  a success drops it (version 1 output).
- **Budget**: a 70,000-character block reason is shortened to the
  diagnostic budget, and the hooks see the shortened message.
- **Nested**: a caller gets `tool_unavailable`, `invalid_arguments` and
  `blocked` with their codes, as errors without a value, and a success
  without a code.
- **Aborted**: the abort closure on a real stored round writes the
  `aborted` and `tool_unavailable` blocks for calls never started; the
  result-less endings map as decision 6 says.

- **A later error after a success** keeps no diagnostic (review round 1).
- **A long argument error**: a 70,000-character `prepare_arguments` error
  settles `invalid_arguments` with the message shortened to the diagnostic
  budget (decision 10; faulted the tool task without the change).

Twenty of the twenty-two cases fail without the change (the two
success-drop cases guard decision 3). `test_tool_callers_structured.py`
now declares only the rendered code for these results and fails without
the change (the nested codes are missing). Updated expectations:
`test_tool_hooks.py`, `test_tool_rounds.py`, `test_round_settlement.py`,
`test_agent_generation.py`, `test_tool_adapters.py`,
`test_tool_mcp_extension.py`, `test_tool_nested.py` (the probes record a
result on one line), `test_tool_interrupted_readers.py` and
`test_tool_boundaries.py` (the live malformed-arguments receipt is version
2; a store written with the pre-DE24e2d `_reject`,
`tool_support.legacy_harness_results`, keeps the version 1 receipt
covered), and `test_completed_projection.py` (decision 9: the expected
tool output is read from either carrier, and the unoffered call's
published output is the empty version 2 output with its
`tool_unavailable` diagnostic; this assertion fails without the change).

## Not adapted in DE24e2d

- `interrupted`, `restart_limit` and `abandoned` keep their DE13b/DE25d
  texts, and a nested call's `faulted`/`orphaned` fallback stays text
  without a diagnostic (Pi `fallbackResult` codes it).
- The generation-written `aborted` results do not pass `afterTool` (Pi's
  tool `abort` handler runs it), as before.
- A Harness result a hook turns into a nested success still gets no output
  value (DE24d).

## DE24e2d review round 1

Codex `gpt-6.2-sol` (effort high, baseline `03c93dc7`) found four
Warnings, all taken: the manifests' closures still pinned the docs as they
were before the docs edit (rehashed again); the live malformed-arguments
receipt tests in `test_tool_interrupted_readers.py` and
`test_tool_boundaries.py` still expected version 1 (now version 2, with a
historical store for version 1); a hook that made a success followed by
one that returned an error brought the diagnostic back (`after_tool` now
tells the builder whether the result stayed an error through every
accepted hook; the new case fails without the fix); and the open DE37b
work order still described the old stored shape (a dated note there).

## DE24e2d review round 2

Codex `gpt-6.2-sol` (effort high, baseline `7a6d0682`) found two
Warnings. Taken: hooks after one that made the result a success still got
the diagnostic's `message` (now `None`; the round-1 case pins it and fails
without the fix), and the DE37b work order still carried the old
`rejection` field and 16,384-character clip in its acceptance and table
(rewritten to the stored diagnostic). Disputed in part: such hooks keep
`code`, which names who wrote the result (DE22b), not the diagnostic.

## DE24e2d review round 3

Codex `gpt-6.2-sol` (effort high, baseline `ff02193e`) found two Warnings,
both in the DE37b work order this slice rewrote, both taken: decision 6
still said `_reject` writes the runtime path's `rejection` field, and it
identified a call-phase rejection by its diagnostic code, which a tool can
report too. The work order now separates the two paths and identifies the
rejection by provenance (receipt without intent, `ending: completed`).

## DE24e2d review round 4

Codex `gpt-6.2-sol` (effort high, baseline `4268cd65`) found one Warning in
the DE37b text of round 3: a hook's own error after a success has both
provenance markers but no diagnostic. Taken; since this was the second
round in a row about text this slice added to the DE37b work order, the
fix only states the stored facts (the tool never ran, so a diagnostic
there is the Harness's and present exactly while every hook left an
error) instead of adding rules. The reviewer already runs at `high`, the
harness's highest effort.

## DE24e2d review round 5

Codex `gpt-6.2-sol` (effort high, baseline `2cd7a3de`) found one Warning in
the same DE37b text: a pre-DE24e2d rejection whose text exceeded the output
bound was stored as version 2 without diagnostics. See round 6.

## DE24e2d review round 6

Codex `gpt-6.2-sol` (effort high, baseline `70b5bae9`) found one Warning:
round 5's rule (every error without the diagnostic is ordinary) conflicted
with DE37b's runtime and ending-based cases. The loop asked to simplify
(rounds 3 to 6 all on DE37b text this slice added): the DE37b work order
now states only what DE24e2d changed (the stored shape, no `rejection`
field for `_reject`) and leaves how `returned()` identifies a call-phase
rejection and maps pre-DE24e2d ones to DE37b, which owns that mapping.

## DE24e2d after the rebase onto main (2026-12-09)

The batch gate found `test_completed_projection.py` failing: its
expectation read only the version 1 carrier (decision 9; the projection is
right). The cumulative review over the rebased slice (Codex `gpt-6.2-sol`,
effort high, baseline `49967afb`) round 1 found two Warnings, both taken:
a `prepare_arguments` error longer than a result message faulted the tool
task (decision 10, test added), and the release note promised a receipt
and `tool_output` also for the generation-written results (limited to the
tool task's `call` phase results). Round 2 found the release note still
too broad (a hook can add text or drop the diagnostic; generation-written
results keep `details.code`), taken, and a stale case count (Suggestion,
taken).
