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
| DE24b | Nested keyed calls: a running durable tool calls another tool through `ToolContext.nested_tools`; each call is a `pi.tool` task (input `kind: "nested"`) owned by the caller, admitted under its key in the caller's `pi.tool.nested-call` document family, run by the caller's phase host, and its result stored in that document. Key reuse with another tool or other arguments is refused before any effect; an unsafe nested call interrupted after its intent settles a stored `interrupted` error that the caller receives, without running again. | Open |
| DE24c | Nested restart counting and abandonment (U06): a replay-unsafe caller's nested calls are flagged `abandonOnRestart`; a crash counts the caller and its nested calls; a replay-safe caller reattaches by key. | Open |
| DE24d | Structured output against `output_schema` (Pi `structuredOutputError`, `finalResult`), nested result mapping (`structuredOutput`, diagnostics, no `control`), nested usage recorded once. | Open |
| DE24e | pi-schema validation, coercion and error wording (U49) for tool arguments, and the extension/MCP tool adapters for the durable tool task. | Open |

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
