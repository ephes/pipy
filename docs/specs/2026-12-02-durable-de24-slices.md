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
| DE24e | The extension/MCP tool adapters for the durable tool task. The pi-schema coercion and error-text port (U49) is its own later slice for both loops (coordinator decision, 2026-12-02). | Open; scoped below for DE25 |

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

## DE24e scope (not started, for DE25 or its own slice)

Not reached in this worker run; what it needs, from the pin:

- **pi-schema coercion (U49).** `packages/schema/src/coerce.ts` runs three
  passes: optional nulls dropped, TypeBox 1.3.27 `Value.Convert` rules keyed
  on JSON Schema structure (`null` to `"null"` for a string, `"3.5"` to 3 for
  an integer, a single value to a one-item array, the first union branch
  whose conversion passes, through `$ref`), then Ajv-style primitive
  coercion by `type`. Native `tools/foreign_schema.py` ports only the first
  and third passes (the 1.4 `coerceWithJsonSchema`, not through `$ref`).
- **Error wording.** `packages/ai/src/utils/validation.ts` reports
  `Validation failed for tool "<name>":` with one `  - <dotted path or
  root>: <pi-schema message>` line per error and the received arguments;
  messages come from pi-schema's `explain.ts`. Native wording is pipy's.
- **Shared with the ordinary loop.** pi-ai's `validateToolArguments` is the
  ordinary loop's validator too, so porting U49 changes the non-durable
  loop's coercion and error text as well. Coordinator decision
  (2026-12-02): the U49 port (coercion and error text) is its own later
  slice that changes the durable and the ordinary loop together; DE24e
  does not take it. The DE24d structured-output check then uses the same
  validator and wording.
- **Extension/MCP adapters** for the durable tool task (registrations from
  extensions and MCP servers, their `callable` set, `parent` on hook
  calls), and a Pi 1.5 comparison case over `tool-args-typebox` and
  `harness-structured-output`.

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
