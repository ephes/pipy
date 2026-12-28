# Durable hooks and replay (DE22)

Extensions installed in the durable [registry](durable-agent.md) can hook the
built-in tasks. A hook runs inside a task phase, off the Session line, and
its result counts only once the commit that consumes it is stored. This page
is the replay guide for extension authors. It follows Pi 1.5.0
`HookRunner`/`HookApi` (pin `f9a26365`). Code:
`src/pipy_harness/native/durable/hooks.py`.
[Work orders](specs/2026-12-02-durable-de22-slices.md)

## Handlers

`Hook(task, handlers)` names a task and maps exact hook names to callables.
A `dict` is copied into a read-only mapping when the `Hook` is built, so a
later change to the caller's dict changes nothing that was installed:

```python
Extension("audit", hooks=(Hook("pi.tool", {"afterTool": after_tool}),))
```

A handler gets the hook's arguments, then a `HookApi` and the phase's
`TaskContext`; it may be a function or a coroutine function. A phase asks
the handlers of the conversation's selected extensions in extension order.

| Rule | Behaviour |
| --- | --- |
| A handler raises | The error is reported to the Session's `on_report` as an `extension_error` with the task and the extension's name ([reports](durable-reports.md)); the next handler runs. A hook may define its own rule instead: a throwing `beforeTool` blocks the call and is not reported (Pi). |
| A handler raises while the invocation is cancelled | The error propagates and ends the phase. Nothing the hooks decided is committed. |
| `asyncio.CancelledError` | A real cancellation of the phase's asyncio task propagates. A handler that raises `CancelledError` itself counts as a handler error (`HookCancelled`): reported (or, for `beforeTool`, a block), or ending the phase while the invocation is cancelled, so an abort still finishes and the Session does not fail. |
| What a value means | The hook's own rule (for example the first `block` of `beforeTool` wins). |

The registry snapshot and settings are taken once per phase and `pi.agent`
is read in one commit, as for prepare (DE21c). Without an agent source no
hook runs.

## Adapted hooks

Native runs only the hooks it adapted. For a built-in task, a selected
extension whose handlers are not a mapping of names to callables, or that
names a hook outside this table, makes the phase refuse
(`UnadaptedHook`) before it does anything else. The task faults with a
message naming the extension and the hook, so an unadapted hook is never run
or skipped silently, in a fresh run or in recovery.

| Task | Adapted | Refused (not adapted yet) |
| --- | --- | --- |
| `pi.generation` | `beforeProviderRequest`, `onYield`, `afterTools`, `afterRun`, `onRunEnd` ([run ends](#seeing-every-run-end-onrunend)); pipy's own `prepareRequest` and `providerHeaders` ([DE44ze](#provider-request-and-header-hooks-de44ze)) | `beforeRequest`, `afterResponse` |
| `pi.tool` | `beforeTool`, `afterTool` | none |
| `pi.compaction` | `beforeCompact` (DE29d, see [compaction](durable-compaction.md#hooks-retries-and-recovery-de29d)); pipy's own `providerHeaders` (DE44ze) | none |

A generation with an agent source checks the `pi.generation` and `pi.tool`
hooks in prepare, so the run faults before any provider request, and
checks the `pi.generation` hooks again before a recovered request or poll
is dispatched. A tool task checks its hooks at the start of its `call` and
`execute` phases, the ones that run hooks. Its `settle` phase only stores
a result the hooks already shaped (the receipt committed before it), so it
neither runs nor checks hooks. A registry change before recovery therefore
cannot slip an unadapted hook into a phase that runs hooks. A refused poll
first cancels its remote job. A compaction checks its hooks at the start of `select`, the
phase that runs `beforeCompact`, through the scheduler's agent source, and
again in `summarize` when an installed extension has a `providerHeaders`
hook (DE44ze).

A tool task reads its hooks from the agent source of the scheduler that
runs it: `TaskScheduler(..., agent=source)`, one source per scheduler, as
Pi's Harness has one registry (DE23b, [reload](durable-reload.md)).
`define_tool_task` takes no source of its own. The source does not depend
on which `pi.generation` definition the scheduler runs, so a host may wrap
the generation's phases or abort, or add a phase: the tool tasks still run
the hooks the conversation's agent selects. A generation built with
`agent=True` (its support descriptor says `"agent": true`) reads the same
source, so the generation and its tool tasks never disagree; on a scheduler
without a source it faults in prepare, before any provider request, and
before a recovered request is dispatched ("The generation reads an agent
source the scheduler is not bound to"). A tool task on a scheduler without a source whose running
`pi.generation` reads an agent faults before it runs anything ("The running
pi.generation reads an agent the scheduler is not bound to"), so recovery
never skips hooks. Without an agent source on either side no hook runs, except those the tool
task itself brings: a product session's fits the images of its caller's tools.

The scheduler takes the registry snapshot of each `pi.generation` and
`pi.tool` phase as the phase starts (before its first read; other kinds,
which may not read the agent, keep no snapshot alive and read the current
one when they ask): a registry change during the phase (even one a
hook makes) applies from the next phase, so `beforeTool` and `afterTool`
of one call come from one snapshot.

A handler mapping that is empty selects nothing.

An extension task's hooks are its own contract: any name is accepted and the
task invokes them itself.

## Tool hooks (DE22b)

`beforeTool(call, api, context)` runs after the arguments are validated and
before the intent is committed. It may return `None` or exactly one of
`{"block": reason}` (a string), `{"sleep": {...}}` (an object, see
[holding a call](#holding-a-call-for-an-answer-pi-16)) and
`{"arguments": {...}}` (an object). The
first block or sleep wins and later handlers do not run; otherwise each
replacement is what the next handler sees. A handler that raises or returns anything
else (`{}`, `{"block": None}`, two keys, arguments that contain themselves
or an object key that is not a string) blocks with its error text (its type
name when the error cannot be formatted, also when formatting raises
`CancelledError`; a real cancellation of the phase ends it before the tool
runs). A value shared by two fields is
copied into each. Replaced arguments the intent cannot store (an integer beyond
2⁵³) settle `invalid_arguments` without running the tool. A block
reason is cut to 16,384 characters so the blocked result stays storable. The
remaining arguments are validated again; refused ones settle
`invalid_arguments` without running the tool. A blocked call settles an
error result without output and with the `error` diagnostic `Tool call
blocked: <reason>`, code `blocked` (DE24e2d, see
[Harness results](durable-tools.md#harness-results-as-diagnostics-de24e2d)).

### Holding a call for an answer (Pi 1.6)

A `beforeTool` hook can hold a call, for example until a person approves it. It
returns what the call waits for: [signals](durable-task-runtime.md#signals-and-waits-for-any-task-pi-16),
a deadline (`until`, in milliseconds), or both.

```python
APPROVAL = define_signal("app.approval", 1, {"type": "boolean"})

async def before(call, api, context):
    if call.name != "bash":
        return None
    answer = await api.read_signal(APPROVAL, "bash")
    until = await api.memo("approval.until", api.now() + 86_400_000)
    if answer is None:
        return {"sleep": {"signals": [APPROVAL.key("bash")], "until": until}}
    if answer.kind == "expired":
        return {"block": "Nobody answered within a day"}
    return None if answer.value else {"block": "Not approved"}
```

`scheduler.signal(task_id, APPROVAL, "bash", True)` answers. While it waits, the
call has not started, and nothing of it needs a running process.

- **Every wake asks all `beforeTool` hooks again**, from the first. A hook
  therefore reads the answer instead of remembering that it asked, and keeps
  its deadline in a memo, or each wake would move it.
- **Opening the store and every change of the registry wake a held call** before
  its time. The hooks installed then decide, so a call whose hook was removed
  runs.
- A sleep without signals and without `until`, or on a key that already served
  a wait, ends the call with the error `invalid_park`.
- An abort ends a held call like one that has not started.
- A held call keeps its place: later calls of a sequential round wait for it,
  and so does the tool that made a nested call.
- [Live slots](durable-rpc.md) show `sleeping`. While a wake asks the hooks, the
  slot says `running` (Pi keeps `sleeping`).

`afterTool(call, result, api, context)` runs on every result the native tool
task writes (see the open parity gap below), before the commit that stores
its receipt: the result of an executed
call (failures included) and the error results for `tool_unavailable`,
`invalid_arguments`, `blocked`, `invalid_park`, `interrupted` and
`restart_limit`. `call` is
a `ToolHookCall` with
`id`, `name`, `arguments` (a fresh copy for each handler, which may hold
values the durable JSON domain refuses, such as an integer beyond 2⁵³; for
`invalid_arguments` from the model, its arguments parsed again or its raw
text when they are not JSON or nest beyond the parser; for refused
`beforeTool` replacements, the replacement), `code`, which names the Harness's result
(`None` for one the tool returned), `message`, the message of the Harness's
diagnostic for `tool_unavailable`, `invalid_arguments`, `blocked` and
`invalid_park`, whose
results have no output, and for the `aborted`, `interrupted` and
`abandoned` results of an abort (DE45c-R4; Pi carries it in the result's
`diagnostics`;
`None` otherwise, and for every hook after one that made the result a
success, since the diagnostic is then gone, DE24e2d), and `parent`: for a
nested call a
`ToolHookParent` with the calling tool task's ID (`task_id`) and call ID
(`call_id`), `None` for a model-issued call (Pi `ToolHookCall.parent`,
DE24e1), and `started` (native, DE44v): for an abort's result whether the
call's intent had committed, so its `beforeTool` hooks had let it run
(`None` for every other result). `beforeTool` gets the same `parent`. A handler returns `None`, a
`ProductContent` or an `AgentToolResultTransform`, applied as the ordinary
loop's `transform_tool_result` applies a policy's. Every handler (of both
tool hooks) gets detached copies of the call and the result, so it changes
the stored result only through its return value. A transform the stored
output cannot hold (an interrupted or failed ending keeps an error result)
is reported and the previous result is kept. The stored receipt, the result
entry and the next request carry the transformed result. A result the
Harness wrote itself (`invalid_arguments`, `blocked`, `interrupted`,
`restart_limit`) keeps no structured content after the hooks, also when a
hook turned it into a success: the tool never produced one (Pi
`afterHarnessResult`, DE24a). Later hooks still see what an earlier one
returned, as in Pi (a plain JSON copy, so also a value the stored output
could not hold); the stored output is built without it, so an unstorable
value cannot undo the hook's other changes.

At the restart limit the hooks run on the `restart_limit` result; once the
task was cut off more often than that they do not run, since they may be
what cuts it off (Pi `salvageable`).

**Abort results (DE45c-R4).** Pi runs `afterTool` on every result a tool
task writes, the results of an abort included. Since DE25a an unoffered
call settles `tool_unavailable` in its own task through `afterTool`
([tool rounds](durable-tools.md#tool-rounds-de25a)). Since DE45c-R4 the
tool task's abort handler (`abort_tool_task`) settles a call without a
receipt as Pi's does: `tool_unavailable` for an unoffered call, `aborted`
for an abort that is not a restart, after a restart `interrupted` (it may
have run) or `abandoned` (not started), each with the output, details and
diagnostics the call reported so far and the code's diagnostic
(`fromSlot`; a nested call keeps no output). The hooks run unless the
attempt is the last the restart limit allows (`restarts < limit - 1`,
since they may be what cuts it off); the result is bounded by the called
tool's output limits after them (Pi `toolForLimits`; none for an
unoffered call), also a nested call's result for its caller and at the
last attempt, where no hook runs and none is checked. A model-issued call appends its result
entry and a nested call stores its result for its caller; the
generation's abort keeps the entry and writes results, without hooks, only
for calls that never started. A receipt that committed before the abort
still settles the call. Declared difference: nested calls a settling or
restarted caller ends in its own commit (`end_nested`, DE24c) settle as
built, without `afterTool`.

Pi carries the result's code in its diagnostics; native passes it as
`call.code`.

## Generation hooks (DE22c)

`beforeProviderRequest({"model": spec, "payload": request}, api, context)`
runs before every new provider request of the request phase: a fresh one,
a retried one and one recovered after a crash or close. It is a generation
hook: a compaction's summarizer request runs only `beforeCompact` and is
sent as the compaction built it (Pi, U47; DE45c-R4). A poll of a deferred
request sends no new request and runs no transform (its hooks are still
checked). Each handler gets detached copies of the model (its mappings and
sequences such as a list or tuple `compat`, every mapping inside as a read-only copy) and of the request (through the canonical codec, keeping
the live client identity and header callback). `payload` is
the native provider seam's `ProviderRequest` (Pi passes the provider body
pi-ai built; native providers build their body from this value). A handler
returns `None` or `{"payload": ProviderRequest}`, which replaces the
request for that attempt only and is what the next handler sees. The saved
request snapshot, its offered tools and the receipt are unchanged, so a
call to a tool the hook added settles `tool_unavailable`. A replacement for
another provider or model, or any other value, is reported like a throw and
the previous request is kept, as is one `snapshot_provider_request`
refuses (validated with the saved request's client identity). What the
next handler and the provider get is the validated request (for example
with duplicate tools removed). The client identity and header callback stay
the Harness's.

## Run-end tasks (DE22d)

`afterRun(run, api, context)` runs once a run really ended with an answer:
a successful final answer (no tool calls) of a generation whose agent
selects an `afterRun` hook. `run` is a fresh dict per handler with
`reason` (`"answer"`), `first`, `answer` and `last` (entry IDs; read the
run's history with `api.entries({"minEntryId": run["first"],
"maxEntryId": run["last"]}, limit)`). A handler returns `None` or
`{"tasks": [hook_task(task, input), ...]}`
(`hook_tasks.hook_task`, Pi `hookTask`).

| Step | Behaviour |
| --- | --- |
| Answer | The answer's commit stores the answer and moves the generation (version 2) to `finish`. It is not terminal, so its conversation stays busy: input is queued, not started. |
| `finish` | The hooks run in extension order. Each request is checked off the line: not a built-in (`pi.*`) task, installed in the phase's registry snapshot, a JSON input, and the installed definition's `initial()` returns synchronous JSON naming one of its phases. A request that fails is reported with the hook's extension (several from one hook as one report, `N afterRun task requests were rejected`); the others are still created. A throwing hook is reported and the next one runs. |
| Creation | The commit that moves to `drain` creates every accepted task from its installed definition with the checkpoint already computed (`initial()` runs once), owned by the generation, foreground. Without any, the generation completes at once. |
| `drain` | The generation waits until every task is terminal, whatever its outcome (an aborted or failed task included), then completes with `{"entryId": answer}`. |

Replay: a crash or close in `finish` asks the hooks again (nothing was
created yet; decisions belong in `api.memo`). Once `drain` is stored they
are never asked again; the tasks recover under their own replay policy.
A `finish` or `drain` cut off the restart limit times ends `completed`
without the tasks it would still have waited for; the text
`The generation was interrupted … in its finish phase` is reported to the
Session's `on_report` sink as `task_interrupted` (`restart_limit`, with the
stored restart count; [Reports](durable-reports.md)). An abort of the
generation in `finish` or `drain` ends it `aborted` without a run failure,
as Pi does (the product's `abort()`, DE43c4, reaches it in any phase). A task whose definition the scheduler does not have keeps the
generation waiting.

`first` is the newest user message before the generation's first own entry
(the answer when there is none, as Pi does for a run without a recorded
first entry). A product run holds the same way (DE25c1, also a retry the
run was handed to, DE25c2; see [Product sessions](durable-product-session.md#agent-source-de25c1)). A run that a round
of terminate results ends holds the same way, with `reason`
`"terminate"`, the round's tool-calling answer as `answer` and its newest
result as `last` (DE25b1, [round settlement](durable-tools.md#round-settlement-de25b1));
a run the turn limit ends does not run `afterRun`. [Comparison](specs/2026-12-02-durable-de22-slices.md#de22d2-acceptance-and-pi-comparison)

## Tasks that decide (`afterTools` and `onYield`)

Like `afterRun`, these two hooks may start tasks (Pi 1.6). Their results
decide how the run goes on, for example a review of an answer or a test run
after a round of edits:

```python
async def after_tools(assistant, results, api, context):
    return {"tasks": [hook_task(run_tests, {"round": assistant})]}

async def on_yield(answer, api, context):
    return {"tasks": [hook_task(review, None)]}
```

| | `afterTools(assistant, results, api, context)` | `onYield(answer, api, context)` |
| --- | --- | --- |
| Asked | When every call of a round has ended. `assistant` is the round's answer entry, `results` its result entries in call order. | For a final answer, before its commit. |
| Which hooks | Every one; their tasks are collected in extension order. | The first that decides, also when all its requests are rejected. |
| While the tasks run | The generation waits in `afterTools`; the round is not closed yet. | The answer is stored and the generation waits in `yield`. The run's inputs stay open. |
| A task completes with | `{"terminate": True}` ends the run, as if every call had asked to terminate. `None` or `{}` decides nothing. Another result is reported as `extension_error` and decides nothing. | `{"continue": text}` continues the run with that text. The first valid one in creation order counts; anything else is ignored. |
| Otherwise | The round ends as usual. | The answer ends the run; `afterRun` applies. |

A task that fails or is aborted decides nothing. Requests are checked and
created as for `afterRun`. A message or reset queued while `onYield` tasks run
wins over their continuation, as it does over a hook's own `continue`.

Replay: a crash before the tasks exist asks the hooks again; after that they
are never asked again for the same round or answer. A run whose answer waits
in `yield` has answered. If it is aborted, faults or reaches the restart limit
there, its inputs are `done` with that answer, no failure is recorded and the
queue stays; `onRunEnd` sees `cut`. In `afterTools` the run ends as it would
in the `tools` phase.

Differences from Pi: a decision has no `kind` key, and a continuation is
text. Pi raised its generation version for the two phases; pipy keeps version
2. An older pipy refuses a generation that waits in one of them; open the
store with this version again to let it finish. Code:
`src/pipy_harness/native/durable/hook_tasks.py`. Tests:
`tests/durable/test_hook_tasks.py`.

## Seeing every run end (`onRunEnd`)

`onRunEnd(end, api, context)` (Pi 1.11) observes each run's end, however it
ended. It suits state a host keeps in memory per run, such as a status line
or a timer that stops with the run:

```python
def on_run_end(end, api, context):
    status.pop(api.conversation_id, None)

Extension("status", hooks=(Hook("pi.generation", {"onRunEnd": on_run_end}),))
```

`end` is a fresh dict per handler. Read the run's history with
`api.entries({"minEntryId": end["first"], "maxEntryId": end["last"]}, limit)`.

| Key | `kind: "answered"` | `kind: "unanswered"` |
| --- | --- | --- |
| `taskId` | The generation whose commit ended the run | same |
| `reason` | `"answer"`, or `"terminate"` for a round whose calls all asked to end the run | `runFailure`'s reason (`model_error`, `turn_limit`, `aborted`, `faulted`, `reset`, …) |
| `detail` | – | `runFailure`'s detail, if any |
| `first` | The run's first entry | The run's first entry, if it has one |
| `answer` | The answer's entry | – |
| `last` | The answer, or the terminating round's newest result (or its handoff's reset) | The conversation's newest entry when the run ended, without what the ending commit placed for a later run |
| `cut` | Only when the `afterRun` or `onYield` tasks the run waited for did not finish: `aborted`, `faulted` or `restart_limit` | – |

- **When.** Once the commit that ends the run is stored and has left the
  Session line, before a run that commit started sends its request. A run
  held for its `afterRun` tasks ends when they do, not at its answer. A
  continuation or a tool round ends no run.
- **Never awaited.** The handlers of the extensions the conversation selected
  at that commit are started in extension order, from the registry and
  settings of that moment. An async handler runs on; it delays no run and no
  later handler. When the Session closes, `context.signal` is set and the
  handler's task is cancelled. Close waits only for a handler that ignores
  its cancellation.
- **Failures** are reported as `extension_error` with the extension and the
  conversation, and change nothing.
- **Not stored, not repeated.** Only the process that stored the end calls
  the hook. After a crash right behind that commit nobody does, and a
  reopened store never repeats a call. A host that must not miss an end reads
  the submissions.
- **Retries.** A run ends once. An operator retry of a run that already ended
  calls no `onRunEnd`, although its generation runs the other hooks; its
  outcome is in the run's `attempts`. A retry that was handed a run still
  active ends that run and calls the hook with its own `taskId`.
- `api` has `conversation_id`, `now()`, `entry`, `entries`, `snapshot` and
  `snapshot_as_of` (committed reads). No task runs the hook, so there is no
  `task_id` and no `memo`.

Differences from Pi: `api.models` is missing, as in `HookApi`. A caller that
waits for the run on another thread may continue before the hook is called;
Pi calls it first. Generations without a product run (no `pipy.run` document)
end no run, and neither does the open that settles a run an old store had
left without an end. Code: `src/pipy_harness/native/durable/run_ends.py`.

## Continuations (`onYield`, DE25c2)

`onYield(answer, api, context)` runs for a successful final answer (no tool
calls) of a generation whose agent selects it, before the answer's commit
and off the Session line. `answer` is the stored `AgentAssistantMessage`.
A handler returns `None`, `{"continue": text}` or `{"tasks": [...]}`
([below](#tasks-that-decide-aftertools-and-onyield)); the first decision in
extension order wins and later handlers are not asked. Anything else (a
non-text continuation, other keys, text beyond the user message bound) is
reported with the hook's extension and the next handler runs.

The answer's commit takes the continuation only when the conversation's
inbox holds no steer or follow-up and no queued reset (Pi
`takesContinuation`); otherwise the answer ends the run as without a
continue and `afterRun` applies. A taken continuation stores the answer,
places what the final boundary selects (only writes then), appends the text
as a `pi.user` entry and sends the next request; the run keeps its inputs,
no `afterRun` hook is asked for that answer, and the run's turn count
(`maxTurns`) starts over. Pi hands the run to a new generation; native
continues it in the same generation, as at a round end, and stores where
the count starts over (`turnBase`) in the generation's `pi.generation.next`
document. A retry generation leaves the inbox to a later boundary, as when
it ends (DE19c). Generations without a product store have no inbox, so a
continue is always taken.

Replay: a crash before the answer's commit asks the hooks again; once the
continuation is committed they are not asked again for that answer.
Bounding continuation loops is the extension's job, as in Pi.
[Work order](specs/2026-12-02-durable-de25-slices.md#de25c2-acceptance)

## Ordinary extension hooks and commands (DE44v)

The ordinary routes under the durable policy (`pipy -p`, `--mode json`,
`--mode rpc`, the terminal and the ordinary SDK) run part of what an
ordinary extension registers with `api.on(...)` and
`api.register_command(...)`, with the ordinary meaning. Code:
`src/pipy_harness/ordinary_hooks.py`.
[Work order](specs/2026-12-09-durable-de44-slices.md)

| Ordinary part | Runs on the durable route as | Kept by |
| --- | --- | --- |
| `tool_call` hooks | the `beforeTool` hook of a `pipy.hooks` registry extension: after the arguments are validated, before the intent commits; `event.input` changed in place replaces the arguments, a `ToolBlock` blocks the call, a raising hook blocks it (`extension tool_call hook error`) | the call's intent (the arguments) or its blocked result |
| `tool_result` hooks | its `afterTool` hook, on a result the tool returned and on the `aborted` result of a call whose intent had committed (`ToolHookCall.started`), not on a result the Harness wrote instead of running the tool (blocked, invalid, unavailable, interrupted, an abort before the intent); a `ToolResultTransform` replaces the result (on an abort's result without its `structured_content`, which a Harness result never keeps, Pi `afterHarnessResult`) | the receipt, the result entry and every later request |
| `input` hooks | at the prompt boundary, after an extension command and before skill or template expansion; `InputTransform` replaces the text, `InputHandled` admits nothing; `@path` and `@image:` references resolve from the text they leave (DE44t), as the ordinary loop resolves them after its `input` hooks | the admitted input |
| extension commands | a prompt `/name args` runs the command before the `input` hooks (Pi `prompt`); a typed terminal line runs it after the terminal's built-ins and skills, templates and custom commands of the same name (the ordinary `dispatch_command` order): no run, nothing stored; RPC `get_commands` lists them | nothing (the command writes nothing) |

Each route keeps its ordinary answer to a prompt that admits nothing:
print writes nothing to stdout and exits 0, JSON writes only the session
header, RPC answers `{"disposition": "handled"}` (a failed command writes
Pi's `extension_error` line first; `steer` and `follow_up` naming a command
answer `Extension command "/<name>" cannot be queued. …`), the SDK's
`submit` returns the last result unchanged and the terminal sends nothing
(a typed command that fails shows `pipy: extension command /<name> failed
(<error type>)`; text typed during a run, steering or follow-up, meets
the `input` hooks before it is queued and not again when it falls back to
the next prompt, where it stays a prompt). In print and JSON a failed command writes
`Extension error (command:<name>): <error>` on stderr. A prompt-mode
`input` hook runs before the store is opened, a command once it is open; a
handled first prompt still creates the session (an empty store), as the
ordinary print still writes its session file. An RPC resend of a committed
request `id` is answered with its submission without running a command or
a hook again or reading a file reference again, whatever (non-empty) text
it carries. The terminal's line mode (DE44w) runs commands and `input`
hooks as the editor does.

**Replay (decision).** A hook's result is not stored on its own: it is
kept by the commit that consumes it, as Pi durable 1.5.0 `HookRunner`
does. A crash before that commit (the intent for `tool_call`, the receipt
for `tool_result`) runs the hooks of that boundary again when the run is
recovered; after it the stored arguments or result are replayed and the
hooks do not run again for them, so a recovered request is the request
the crashed writer would have sent. `input` hooks run before the
admission commits, so a crash before it leaves no input to recover; the
prompt is sent again and the hooks see it again, as in the ordinary loop.
Recording each result in a separate commit would add a write per hook
and still leave the window between the hook and that write; ordinary
hooks have no memo (`HookApi`) to deduplicate an effect, so an effect a
hook causes outside the session can happen twice after a crash in that
window. A hook with such an effect deduplicates it itself.

**Differences, documented.** The hooks and commands get the context a
durable route gives extension tools (DE44l): the workspace, the extension
flags, the project trust, no UI (`ctx.has_ui` is false, also in the
terminal; a dialog returns its no-UI answer) and `ctx.ui.notify` on the
route's notice line (stderr, the terminal's transcript). A blocked call's
result reads `Tool call blocked: <reason>` (Pi durable's text) where the
ordinary loop writes `blocked by extension: <reason>`, and a `ToolBlock`
with `terminate=True` does not end the run. A command reads the session as
in the ordinary loop: `ctx.session_manager` and `ctx.conversation` show
what is committed when the handler first looks, as the native tree
`/export` writes (`durable_tui_transfer.native_tree`: `durable-<entry ID>`
entries on one branch, `get_session_file` the store; no recorded times,
compaction summaries or model changes). What the same command appends
commits after it. A command's session controls
(`set_session_name`, `complete`,
`set_model`, `set_active_tools`, ...) raise `ExtensionCapabilityError`,
reported as the command's failure; `ctx.send_message` queues as
`api.send_message` does since DE44zg, and `ctx.append_entry` appends a
display-only entry since DE44zi ([Custom entries](#custom-entries-de44zi)). The messages waiting in the
extensions' outboxes (`send_user_message`/`send_message`) after a command
or the `input` hooks are taken whoever queued them (RPC runs commands
concurrently, so a message is not attributed): a custom message with
`deliverAs: "nextTurn"` waits for the next run since DE44zf
([Extension messages](#extension-messages-de44zf)), steers, follow-ups,
`triggerTurn` messages and prompts run since DE44zg
([Extension inputs](#extension-inputs-de44zg)); one without a routing is
dropped by name. `/mcp` is
not an activated extension's command; since DE44za print, JSON and line
mode run it ([`/mcp`](#mcp-de44za)), since DE44zh also the editor, RPC and
the SDK, with its changing forms.
RPC runs `input` hooks on
its command reader: a slow hook delays the commands sent after it, an
`abort` included.

**Every event binds.** Since DE44z the other events run too (next
section), since DE44zc `before_agent_start` and `mcp_servers_change`
([below](#before_agent_start-and-mcp_servers_change-de44zc)), since
DE44ze `before_provider_request` and `before_provider_headers`
([below](#provider-request-and-header-hooks-de44ze)). What still refuses
`extension_hooks` is named in those sections. The explicit hosts
(`pipy durable start`, `tui`, `rpc`) take only tools from extensions, as
before.

### Code that blocks or exits

`sys.exit()` in a hook, a command or a tool fails it like any other exception;
a `tool_call` hook then blocks the call. What earlier hooks decided stays, the
others run, and the session goes on. A `project_trust` hook, which runs before
the session opens, still ends pipy.

This code mostly runs on worker threads, and Python cannot stop a thread. The
first Ctrl+C therefore waits for code that blocks, for example a request
without a timeout. The second Ctrl+C (in the line mode the third one, if a hook
blocks before the run started) ends pipy with exit code 130 after at most 2
seconds, and SIGTERM and SIGHUP end it with 143 and 129 after at most 10. The terminal is restored; nothing else is
cleaned up. The store is in the state a crash leaves, so the next open reports
a tool call cut this way as interrupted. In the terminal, use Escape to abort
the run and Ctrl+C to leave. `pipy durable start` and `pipy durable resume`
still wait for all code they started
([lifetime](durable-headless.md#output-signals-and-physical-lifetime)).

## The other events (DE44z)

The ordinary durable routes run the lifecycle observers and the session
gates an extension registers with `api.on(...)`, with the ordinary
meaning, where the durable route has the same moment. Code: `src/pipy_harness/ordinary_events.py`.
[Work order](specs/2026-12-09-durable-de44-slices.md)

| Ordinary event | Runs on the durable route | Kept by |
| --- | --- | --- |
| `session_start` | `startup` once when the route's lifetime opens, before its first prompt's command and `input` hooks (print and JSON before the store opens, as their command and hooks run there); after a transition with `new`, `resume` or `fork` and the previous session's file (a store path) | nothing (an observer) |
| `session_shutdown` | `quit` when the route's catalog closes, after the store; before a transition's `session_start` with the reason and the file of the session that follows | nothing |
| `agent_start`, `turn_start`, `turn_end`, `agent_end`, `agent_settled` | on the `AgentRunStarted`, `TurnStarted`, `TurnCompleted`, `AgentRunCompleted` and `AgentRunSettled` events the route's committed projection delivers, each after the route wrote it (JSON line, RPC record, terminal row) | nothing |
| `session_before_switch`, `session_before_fork` | before a new or switched session (`target` the path, `new` for a new one) or a fork or clone (`target` the entry, the leaf for a clone) exists; a refusal is `extension_refusal`, writes nothing and notes `pipy: <switch\|fork> blocked by extension: <reason>` | nothing |
| `session_before_compact` | the `beforeCompact` compaction hook (`trigger` `manual`, or `auto` for a threshold or overflow compaction); a refusal declines the compaction (Pi durable's `decline`) and notes `pipy: compact blocked by extension: <reason>` | the compaction task's commit (a crash before it asks again) |
| `user_bash` | before the ordinary durable terminal or line mode runs a `!` or `!!` line (DE44zl), with the route's hook context (no UI); a block, rewrite, `!`/`!!` flip or a supplied result is applied as the ordinary editor applies it | the line's record: a crash before it commits runs the hook again only if the line is typed again |
| `session_before_tree` | nothing to run: no durable route navigates the tree; the terminal refuses it before any hook would be asked | — |

**Agent.** A `session_before_compact` hook runs on every compaction, so
it binds an agent over the built-in extension also with `--no-tools` (the
request is the same: the agent's section renders the stored system
prompt, DE44l).

**Recovery.** The observers and gates write nothing themselves: a run
recovered after SIGKILL runs its observers in the recovering lifetime,
and a tool whose result committed before the kill does not run again
(the store's recovery rules, unchanged). What an observer queues
(`send_message`, `send_user_message`; DE44zg, DE44zi) is held in memory
until the route admits it as an input of its own after the run, also
after a startup resume of an unfinished run; an admission that committed
is part of the store and runs once, one still held when the process ends
is dropped with it (the [extension inputs](#extension-inputs-de44zg)'
recovery rule). A compaction decline is kept by the compaction task's
commit (a crash before it asks again, Pi durable's rule).

**Differences, documented.**

- In print, JSON and the SDK the route projects a run's committed events
  when the run settles, so `agent_start` to `agent_settled` run then
  (after the run's tool hooks; each run's before the next input is taken,
  DE44zi), where the ordinary loop runs them live.
  RPC and the terminal project as facts commit; their observers run on
  the route's event thread, so a slow observer delays the events after it.
- Restored history fires no observer on reopen, as the ordinary reopen.
  The SDK, print and JSON project a run an earlier lifetime left open
  again from its start (its observers run again); RPC and the terminal
  do not.
- `agent_settled` runs after each settled run (`AgentRunSettled`); the
  ordinary loop runs it once when no input waits.
- A compaction with nothing to compact asks no `session_before_compact`
  hook (Pi's `beforeCompact` runs only on a cut). A declined compaction
  answers as Pi durable's decline: RPC `compact` succeeds with `{}`, as
  for nothing to compact (the ordinary RPC answers `compaction refused`),
  the terminal shows `Nothing to compact.` after the extension's notice.
- The contexts have no UI and no session controls (DE44v limits 2 and 4),
  and only a command's reads the session, as in the ordinary loop.
- `before_agent_start` and `mcp_servers_change` run since DE44zc (next
  section), `before_provider_request` and `before_provider_headers`
  since DE44ze ([below](#provider-request-and-header-hooks-de44ze)).

## `before_agent_start` and `mcp_servers_change` (DE44zc)

[Work order](specs/2026-12-09-durable-de44-slices.md)

**`before_agent_start`.** The hooks run once for each prompt that starts a
run, as in the ordinary loop: an idle prompt on print, JSON, RPC, the SDK,
the terminal and line mode, after its command and `input` hooks and before
its admission. A prompt queued on an active run (a steer, a follow-up, a
prompt that meets a recovered run) runs no hook, as the ordinary loop runs
none for a queued input. The hooks are shown the run's template prompt
(`event.system_prompt`) and change its sections in place
(`event.system_prompt_options.sections`, empty at first); the run's prompt
is the ordinary composition (`loop_step._RunSystemPrompt`): a section a
hook sets replaces the prompt's section of that name where it stands or
follows the last one, an empty text changes nothing, an invalid entry is
left out with `pipy: ignored invalid system prompt section '<name>' set by
a before_agent_start hook`, and the appended text follows on a line of its
own. Messages the hooks queue drop with the DE44v notice, except a
next-turn custom message ([Extension messages](#extension-messages-de44zf)).

**Kept by the admission.** The run's prompt is its *system record*: the
admission commit stores it in the run's document (`pipy.run`, field
`system`) and seeds the run's generation with it, so every request of the
run sends it, a retry keeps it and the store's validation checks the
generation's input against it (`product_binding.seed`). The hooks never
run again for a committed run: a SIGKILL after the admission recovers with
the stored prompt; a crash before it leaves no input, and the client sends
the prompt again (the hooks see it again, as in the ordinary loop). A run a
boundary starts for queued input, and a continue, keep the record of the
run before it (the ordinary loop keeps a run's prompt for the input it takes
in); the next idle prompt runs the hooks again. A store from before DE44zc
has no record and reads as before. Pi durable has no `before_agent_start`;
its prompt sections are `pi.system` entries the generation's prepare
appends, which the durable agent's sections still render from the seed.

**`mcp_servers_change`.** Fired once per change of the extensions' MCP
registrations, with the registrations after it, where the ordinary session
takes the changes: after `session_start` (the changes its handlers made,
also after a transition's) and before each prompt that starts a run (the
ordinary turn start), again after that prompt's `before_agent_start` hooks
(what they registered fires before the run's request). A registration made
while an extension loads is no change, as in the ordinary session.
Messages the handlers queue drop with the DE44v notice, except a
next-turn custom message ([Extension messages](#extension-messages-de44zf)).

**Refused by name** (`extension_hooks`, before any store write):
`before_agent_start` while the route lists MCP servers in its
`mcp_servers` section (the ordinary run's sections hold that list, which a
hook may change and which its appended text follows; the durable agent
renders the list per request after the run's prompt), and
`mcp_servers_change` beside the built-in MCP (the ordinary MCP connects
every registration change too; the durable one connects what was registered
at the open). An extension that owns `/mcp` leaves no built-in MCP running,
so its `mcp_servers_change` handlers run without `--no-mcp`; otherwise pass
`--no-mcp` (the SDK: no `mcp` option) to run them. And
`before_agent_start` with a model that takes mid-conversation system
messages (its row's `supportsMidConvoSystemMessages`): a hook's forced
prompt makes the ordinary request send no transcript system message, the
durable agent's `pi.system` rows would still be sent. The start refuses
before any store write; RPC `set_model` and `cycle_model` to such a model
answer the same refusal as their error and change nothing (the session
keeps its model). Should a session still meet such a model, the next prompt
that starts a run refuses before its admission and before any hook runs.

**Transitions.** With an `mcp_servers_change` handler bound, a new,
switched, forked or cloned session fires `session_shutdown`, forgets what
the outgoing session's handlers and commands registered (with its changes
not yet fired), fires `session_start` and then the changes its handlers
made, as the ordinary replacement loads the extensions again. Without such
a handler the registrations are kept across the transition, as before
DE44zc (`get_mcp_servers()` in the replacement's `session_start` still
lists the outgoing session's).

**Differences, documented.**

- A hook that adds a section the ordinary prompt does not name, or appends
  text, makes the run's `pi.system` row one `preamble` section (the request
  is the ordinary one): the durable agent's sections are the ordinary
  loop's fixed names, and the ordinary transcript records the sections
  without the appended text, which it sends without recording.
- A registration change a tool makes during a run fires before the next
  prompt that starts a run; the ordinary session takes it before its next
  provider turn.
- A tool a handler registers after the open raises
  `ExtensionCapabilityError` in the handler, as for every hook and command
  on a durable route (the durable host binds tools at the open and keeps
  no live tool registry; DE44p), where the ordinary session publishes it.
  The servers a handler is told of connect only through the handler, as
  in the ordinary session without the built-in MCP.

## Extension renderers, providers and messages (DE44za)

[Work order](specs/2026-12-09-durable-de44-slices.md)

**Renderers.** The durable terminal (the editor and its line mode) draws
the calls of extension and MCP tools with the renderers the ordinary
session draws stored calls with (its published lookup,
`published_tool_renderer_lookup`): every activated extension's tools with
their own `render_call`/`render_result`, the resolvers extensions
registered with `register_tool_renderer` (in load order, each able to
defer to the next) and the MCP tools' titles. They draw committed rows
only, so nothing they do is stored or replayed; a reopened store's history
is drawn with them too. Code: `OrdinaryCatalog.tool_renderers`.

**Providers.** A provider an activated extension registers hides the
built-in rows of the same name (case-insensitive) in the ordinary catalog
(`ProviderCatalogState`), so the ordinary session sends that provider's
models to the extension's `ProviderPort`. Since DE44zd a durable route
does the same ([Extension providers](#extension-providers-de44zd)); a
model of such a provider that the extension does not list refuses
`extension_providers` by name before any store write (the ordinary catalog
has only the extension's models of it), and RPC `set_model` to one answers
`unknown provider/model`. A provider of another name changes nothing a
durable route sends; one the extension unregisters again hides nothing.

**Messages.** Since DE44zf a custom message with `deliverAs: "nextTurn"`
is a durable record that the next run carries and its message renderer
draws ([Extension messages](#extension-messages-de44zf)); since DE44zg
steers, follow-ups, `triggerTurn` messages and `send_user_message` prompts
run with the ordinary meaning ([Extension inputs](#extension-inputs-de44zg));
a message without a routing still drops by name; since DE44zi a command's
`ctx.append_entry` is a display-only record its entry renderer draws
([Custom entries](#custom-entries-de44zi)).

### `/mcp` (DE44za)

The ordinary `/mcp` (`McpCommand`) runs over the durable host's MCP
manager where the ordinary session runs it without a UI and the durable
route can match what follows:

| Route | `/mcp` | Why |
| --- | --- | --- |
| print, JSON | the status and the usage, notices dropped, no run; `login`, `logout` and `reconnect` refuse `commands` before any store write | the ordinary prompt mode has no UI (its notices are dropped); a changing form would sign out or reconnect before the store opens and validates, so a later refusal of the same command could leave the server changed where the ordinary session would not have run it, and no run boundary follows it in the lifetime |
| line mode | every form, as local notices on stderr (also an initial positional `/mcp`), after a prompt template or command of the name; nothing to choose from (a form that needs a choice among servers says so, as the ordinary line mode) | the ordinary line mode runs them the same way (DE44zh) |
| editor | every form; a bare `/mcp` opens the ordinary manager view (`terminal_manager_view` over the editor's modals), a choice among servers is the editor's selector, a sign-in opens the browser (DE44zh) | the ordinary editor's `/mcp` |
| RPC | `prompt` runs every form and answers `{"disposition": "handled"}`; the notices are `notify` `extension_ui_request` records, a choice among servers a `select` and a sign-in's redirect URL an `input` request the client answers with `extension_ui_response`; `steer` and `follow_up` answer `Extension command "/mcp" cannot be queued. …` (DE44zh) | the ordinary RPC's `transport_ui` dialogs |
| SDK | every form, its notices to the diagnostic sink, nothing admitted (DE44zh) | the ordinary SDK sends them to its diagnostic sink |

*Changes within the lifetime (DE44zh).* `login`, `logout`, `reconnect`
and the manager view change a server's tools within the running lifetime,
as in the ordinary session, whose next turn offers the changed tools. The
durable route binds the catalog again from the same activated extensions
(no second activation, the same hooks) and the tools the MCP manager
publishes now, with the selection and refusals of the open
(`OrdinaryCatalog.rebind`); the product session takes it at the next idle
run boundary, as an open with that catalog would (DE44p: the tools, the
agent, the start's system prompt, the header's catalog rebound by the
admission; a compaction takes none, and refuses `incompatible` while a
failed run's kept inputs and such a change both wait, the next prompt
taking the change and running them). A changing form refuses by name
while a run or compaction of the session is live, executing or queued
(`A durable session changes MCP servers only when no run or compaction is
live or queued; …`; the editor refuses it typed during a run instead of
running it after the run, where the idle dispatch would run the built-in
`/mcp`), where the ordinary session changes the
servers at once; on RPC an input or a `compact` sent while such a form
runs refuses too.
A resent request ID that replays its admission writes nothing.
After a changing form the route also follows every later publication of the
manager's tools (a reconnect the manager view left running ends after the
view closed). A rebinding the open's refusals refuse (say a reconnected
server now lists a tool whose name another tool owns) keeps the bound
catalog and says so on stderr.

The line mode does not echo a typed command line on a non-terminal stdin
(DE44w): the status starts on the input prompt's line. The terminal's
renderer lookup takes the MCP titles of every tool the servers published,
also one `--exclude-tools` drops, as the ordinary `mcp_tool_labels`.

## Extension providers (DE44zd)

[Work order](specs/2026-12-09-durable-de44-slices.md)

A model of a provider an activated extension registers runs on the
extension's `ProviderPort` on every ordinary durable route, as the
ordinary session runs it (`repl_state`: the catalog's
`extension-provider` row, the port its `factory(ProviderContext)`
builds). The route resolves its selection after the catalog binds, with
the ordinary startup's `resolve_cli_selection` over the ordinary
catalog's rows (an extension's provider in place of the built-in rows of
its name; `ordinary_startup.route_profile`), so `provider/model`, a bare
model id, a case variant and a provider without a model pick the model
the ordinary session picks. The SDK binds its row's exact id through
`OrdinaryCatalog.provider_profile`:

| Selection the ordinary startup resolves to | Durable route |
| --- | --- |
| a model an activated extension's provider lists (also a provider replacing a built-in of the same name) | the extension's provider |
| a model of such a provider the extension does not list (the ordinary custom model id) | refuses `extension_providers` before any store write |
| any other row | the built-in provider, as before |

The generation stores the request's settings as the `extension-provider`
checkpoint family (`native/durable/extension_provider.py`): the
selection, the thinking level, the options,
the pricing and the stream options, no credential material (the factory
reads its own environment; the ordinary session gives it neither the
auth store nor `--api-key`). Every attempt builds the port again from the
factory of the provider the route's catalog bound for its lifetime, so
the generation's intent, attempts and receipt are the built-in
families': a committed answer is never requested again, an uncommitted
request is sent again after a crash, and a compaction summarizes with the
same provider. A reopen in another process takes the provider of that
name its own catalog binds, as Pi durable resolves its model from the
host's registry on every request; a spec no catalog binds refuses. The
answer may name the adapter the port delegates to (`api`), as the
ordinary result validation accepts. The SDK names the row with
`DurableProviderProfile(NativeModelSpec(provider, model, model,
"extension-provider"), auth_path=..., env=...)` (no key, client or
`models.json` auth; a `deferred` provider is kept); the explicit durable
entry points (no ordinary catalog) refuse such a profile `incompatible`.
RPC started on an extension model runs it. Since DE44zh
`get_available_models`, `cycle_model` and `set_model` list and accept a
model of an extension's provider as the ordinary RPC does
(`_rpc_selectable_models`): its provider is available, and the ordinary
construction (`ModelRuntime.construct`: the row `resolve_spec` finds, the
extension's factory) builds a tool-capable port, built and dropped before
anything changes. A port without tools, a capability that raises and a
factory that fails leave the model out, and `set_model` to it, or to a
spelling no listed selection has, answers `unknown provider/model` and
keeps the model. Every listed row passes that construction check, so a
built-in row whose port is not tool-capable (the `fake` bootstrap) is left
out as in the ordinary list.

## Extension messages (DE44zf)

[Work order](specs/2026-12-09-durable-de44-slices.md)

A custom message an extension sends with `api.send_message(message,
{"deliverAs": "nextTurn"})` runs on every ordinary durable route (print,
JSON, RPC, the SDK, the terminal and line mode) with the ordinary meaning:
it is context of the next run. Code: `src/pipy_harness/ordinary_messages.py`,
`src/pipy_harness/native/durable/custom_messages.py`.

| Part | Durable route | Kept by |
| --- | --- | --- |
| the message | waits on the route from where the route takes the extensions' outboxes (after a command, the `input`, `before_agent_start` and `mcp_servers_change` hooks), as Pi keeps it until its next run | memory, as the ordinary queue's next-turn context |
| delivery | the admission of the next idle prompt that starts a run (after its `before_agent_start` hooks) places it after the prompt's entry, in the same commit, as a `pipy.custom-message` record | the admission's commit |
| request | the record's model is the user message the ordinary `convertToLlm` makes of it: every request of that run and of every later run sends it after the prompt, a recovered request too | the store |
| display | a displayed one is shown when the route takes it: `<customType>:` and its message renderer's lines (else its content) on the notice line, as the ordinary headless and line-mode session shows it; the editor draws the committed record with the renderer where it stands, also on a reopen | the record's data (`customType`, `display`, `details`) |
| events | none: the ordinary next-turn context emits no agent event; the completed view lists it as a display | — |
| RPC | `get_messages` lists it as a user message, `get_tree` and `get_entries` as Pi's `custom_message` entry; `get_fork_messages` leaves it out | — |

**Recovery.** A message committed with its admission is never placed
again: a recovery after SIGKILL and every reopen send it from the store. A
message not committed when the process ends is dropped with it (it waits in
memory, as in the ordinary session); a print process that only runs a
command ends with what the command sent. A prompt that is queued on an
active run, handled by an `input` hook, a known request or a continue starts
no run and leaves the messages waiting. A session transition (new, switch,
fork, clone) drops what the outgoing session holds, also what its
`session_shutdown` handlers send. A compaction never cuts at the record:
it stays with the prompt that placed it, so a prompt is never summarized
before its own run.

**Refused by name.** A message is dropped when the route takes it, with
`…: N next-turn message(s) dropped (a durable store cannot keep them
exactly)`, when its record, after the ordinary payload coercion
(`safe_custom_entry_data`: values JSON cannot write become text), is not
plain JSON the store keeps exactly (`OwnedJson`: a number with no exact
binary64 value such as 2^53 + 1, two keys alike in UTF-16, a string
subclass the ordinary `send_message` keeps) or not text the strict UTF-8
outputs can write (RPC replies, JSON lines: any surrogate code point, also
a pair kept as two code points); the ordinary payload keeps it. A message
whose own values raise (its `deliverAs`, its details; anything but
`KeyboardInterrupt` and `SystemExit`) is dropped with the DE44v notice, the
others taken with it are not. Messages taken by commands
running at once (RPC) are held in the order they were sent, without one
command waiting for another's extension code: a prompt's admission takes
only the messages before the first one still being taken. A shown message
is sanitized as every diagnostic is.

**The other routings** run since DE44zg ([Extension
inputs](#extension-inputs-de44zg)); a custom message without a routing is
dropped by name. `ctx.append_entry` in a command appends a display-only
entry since DE44zi ([Custom entries](#custom-entries-de44zi)).

**Differences, documented.**

- A message the prompt's own `input` or `before_agent_start` hooks send
  joins that prompt's run, as in Pi; the ordinary loop takes the outboxes
  at its next intake, so there it joins the next prompt's run.
- Every later request carries the record after its prompt (Pi's session,
  and the ordinary session once resumed, where it precedes the prompt);
  the ordinary loop's in-process overlay carries it only in its own run.
- The notice is one line with the route's prefix (`pipy: note: [note]
  …`); the ordinary headless session prints the block on stderr. The
  editor draws it when the admission commits, after the prompt's row.
- A fork or clone copies it as a user message of the child (same
  requests); a reverse export of a store with one refuses
  `unrepresentable`.

## Provider request and header hooks (DE44ze)

[Work order](specs/2026-12-09-durable-de44-slices.md)

The ordinary durable routes run an extension's `before_provider_request`
and `before_provider_headers` hooks with the ordinary meaning. Code:
`src/pipy_harness/native/durable/generation_request.py`, bound by
`src/pipy_harness/ordinary_hooks.py` as the `pipy.hooks` extension's
`prepareRequest` and `providerHeaders` hooks (pipy's own hook names, not
Pi's).

**`before_provider_request`.** The generation's `prepare` runs the
ordinary dispatch (`agent_request.prepare_provider_request`: the hooks in
registration order, each seeing the previous one's result, tools only
narrowed) on the request it built (the agent's sections and tools), before
the provider settings, and saves the result as the request snapshot in the
prepared commit. The answer's tool tasks, their admission and their
recovery authorize by that saved request, and a retry or a recovered
request sends it again: a committed request never runs the hooks again. A
crash before the prepared commit runs them again (the boundary had not
committed, Pi durable's rule). The hooks are shown what the ordinary loop
shows them: `user_prompt` is the provider text of the run's prompt (its
file references expanded) and the messages hold the run's accepted message
as stored. A `user_prompt` rewrite replaces that
message in the request (`ActiveInput.transformed_request_messages`), in
every request of the run, steers and follow-ups included, and the saved
request keeps the rewritten `user_prompt` a provider may read; the stored
history keeps the message as accepted and each request starts from the
run's own prompt, so rewrites do not accumulate. A system prompt rewrite is the request's
system prompt (its system messages are dropped, as the ordinary request
policy does).

**Withheld tools.** A tool the hooks withhold is not offered; the request
stores the withheld names with the saved request (the generation's
`pipy.generation.withheld` document, keyed by the request). A model call
to one settles `tool_unavailable`; a nested call (`ctx.execute_tool`,
code mode's `tools.*`) leaves it out of `ctx.tools`, code mode's
`ALL_TOOLS` and what it may call, as the ordinary loop's nested
eligibility (`agent/loop.py`: the callable snapshot minus the request's
hidden tools); a nested call under a nested call uses its model-issued
caller's request. A tool the agent only hides (code-mode-only, a hidden
declaration) stays callable by tools.

**`before_provider_headers`.** The hooks run once per HTTP request through
the request's header callback, on every generation request and on the
compaction's summary request, and nothing they return is stored (headers
carry credentials). Each runs fail-soft, as the ordinary dispatch.

**Agent.** Both events run on every request, so they bind an agent over
the built-in extension also with `--no-tools`, as `session_before_compact`
does. A host that binds no agent still refuses `extension_hooks` by name
before any store write; no ordinary route is such a host today.

**Differences, documented.**

- Pi durable runs `beforeProviderRequest` per request and stores nothing;
  pipy stores the result, as the ordinary meaning needs (a withheld tool
  stays withheld for the answer's calls and their recovery).
- The contexts have no UI and no model runtime (`has_ui` false); the
  header hooks' context has no session tree. Messages the hooks queue are
  dropped with the DE44v notice.
- A model call to a withheld tool gets the durable `tool_unavailable`
  result text, not the loop's `Tool <name> not found` (DE25).
- A run without its own input in the request's context (a continue, a
  context a compaction cut) takes the latest user message as the accepted
  one.

## Extension inputs (DE44zg)

[Work order](specs/2026-12-09-durable-de44-slices.md)

The rest of the extension messages run on every ordinary durable route
(print, JSON, RPC, the SDK, the terminal and line mode) with the ordinary
meaning (`_route_legacy_custom_message_input`, `CodingInputQueue`): a
custom message with `deliverAs: "steer"` or `"followUp"` (also
`deliver_as`, `"follow_up"`), one with `triggerTurn` the route takes
while no run executes, and every `send_user_message` prompt. The route
routes a message when it takes it from the outboxes, not when it is sent
(DE44zi): what an event hook (`turn_end`, `agent_end`) sends during a run
is taken once no run executes, so a `triggerTurn` message it sent starts
a run after the run; one a hook or command running during a run hands
over at a drain point inside the run (the `input`, `before_provider_request`
hooks, a command) is taken then and dropped as below. Code:
`src/pipy_harness/ordinary_messages.py` (`HeldInput`),
`DurableProductSession.admit_held_inputs`, the routes' drives
(`product_durable.py`, `durable_tui.py`, `durable_rpc.py`). Since DE44zi
every such input is a run of its own, prepared as the ordinary loop
prepares a taken input, and both routes send the same requests
(`tests/durable/test_ordinary_input_parity.py` compares them request by
request).

| Part | Durable route | Kept by |
| --- | --- | --- |
| the message | waits on the route as an input from where the route takes the outboxes (as DE44zf), in the order the ordinary queue takes it: the retained handoffs, then steers, then follow-ups, then prompts, each in the order sent (the ordinary drain delivers the prompts before the custom messages) | memory, as the ordinary queue's extension inputs |
| admission | after the code that sent it (a command, a prompt's `input` and `before_agent_start` hooks, also hooks that handled their prompt) and after each run (what the `session_start`, `agent_end` and other event hooks queued is taken then, as the ordinary loop drains the outboxes before it takes the next input), each input as a run of its own once the conversation is idle (DE44zi): the ordinary loop takes every extension steer, follow-up and prompt as an accepted input of its own after the active run ended (`take_next`; its agent loop has no boundary that takes one into a run). Its run runs the `before_agent_start` hooks and takes the next-turn messages waiting, as any run. While a run is admitted or executes, every input waits on the route; none enters the inbox | the admission's commit, one per input |
| retained handoff | when the run an input starts is admitted, the first steer or follow-up (steers first) held before that input's preparation is retained and goes before every other input, as the ordinary agent loop's end takes one (`take_next_for_agent_loop`) into the retained handoffs before the next drain takes what the run's hooks and tools sent (DE44zi); a typed prompt's run retains the same way, from where the route took the prompt (before its `input` hooks; the prompt carries that place); only the commit that starts a run retains, so a replayed request retains nothing | memory |
| input text | every input, custom messages included, meets the route's `input` hooks and then its `@path` and `@image:` references once, when it is taken for the idle conversation, as the ordinary loop's `CodingAcceptedInputPreparer` treats a taken extension input (DE44zi): the stored message keeps the text sent (the ordinary history keeps the selected content), the hooks' text with its excerpts is its run's provider text (DE44t), a hook may handle it (nothing is sent, what the hook queued runs) | the provider text with the admission |
| request | a custom message is placed as a `pipy.custom-message` record that is its run's input (`data.input`: `steer`, `followUp`, `prompt`), whose model is the ordinary `convertToLlm` user message; a prompt as `pi.user`; next-turn messages follow a run's starting input, as DE44zf | the store |
| display | a displayed custom message is shown when the route takes it, as DE44zf shows one (also in the editor, on its notice line) | the record's data |
| events | the record is its run's user message: JSON and RPC events, the completed view and the editor show it as the user message the ordinary loop accepts for the steering, follow-up or prompt | — |
| RPC | `get_messages` lists it as a user message, `get_tree` and `get_entries` as Pi's `custom_message` entry; `get_fork_messages` leaves it out | — |

`ctx.send_message` of a command queues as `api.send_message` does (it
returns no entry ID: the record commits with its admission).

**Next-turn context from an input's hooks.** A next-turn message an
extension input's own `input` hook queues joins that input's run, as a
typed prompt's does (DE44zf, as Pi); the ordinary loop drains it at its
next intake and sends it with the following input.

**Abort and failed runs.** The inputs waiting on the route are not the
run's queued inputs (none enters the inbox): an abort leaves them, as the
ordinary abort clears only an RPC client's lanes, and they run after a
failed run, as the ordinary extension lanes outlive a failure (DE44zi;
DE44zg withdrew a waiting follow-up on abort and kept it under
`afterFailedRun`).

**Recovery.** Each input commits on its own with its own request key: a
committed one is never admitted or placed again (a recovery after SIGKILL
and every reopen send it from the store; an admission repeated after a
failure replays). One not committed when the process ends is dropped with
it, as DE44zf's held messages. A session transition drops the inputs the
outgoing session holds (the ordinary `clear_extension_inputs`).

**Refused by name.**

- A custom message without a routing, or with `triggerTurn` taken while a
  run executes (the ordinary `in_agent_turn`): `…: N custom message(s) without
  a routing dropped (the ordinary session appends them outside any run; a
  durable session does not)`. The ordinary session persists it in its tree
  without a run (its live requests leave it out, a resumed session sends
  it); Pi steers it into a streaming run and otherwise appends it to the
  agent's context. Decided by DE44zi: the drop stays, since a durable
  record has one meaning in every request and every reopen, so it would
  differ from the ordinary session on one of its two paths.
- A custom message no store keeps exactly, as DE44zf (`…: N custom
  message(s) dropped (a durable store cannot keep them exactly)`). A prompt
  is stored as a typed one (an unpaired surrogate included).
- A custom message whose `input` hooks' text references images (DE44zi:
  `input hooks: N custom message(s) dropped (their text references
  images, which a durable custom message cannot carry)`): the ordinary loop
  attaches them to the run's request, a `pipy.custom-message` record has no
  images.

**Differences, documented.**

- The route admits the inputs after the code that sent them and after each
  run; one sent while a run executes (by `mcp_servers_change` handlers)
  waits for the next of those points. The ordinary loop forwards it into
  the active run at once.
- Pi durable acts on each message at once (a steer joins the streaming
  run at its next boundary, a custom message meets no `input` hook); the
  ordinary loop is the reference here (DE44zi), so the requests follow it.
- A user's own prompt (RPC, the editor) that arrives while extension
  inputs wait is admitted as the route admits it; the ordinary loop's
  agent end would also retain an extension steer for after an RPC
  client's prompt (DE44zi limit 1).
- The editor draws a custom input as its run's user message (its content)
  and shows a displayed one on the notice line when it is taken; the
  ordinary terminal draws the message with its renderer.

## Custom entries (DE44zi)

[Work order](specs/2026-12-09-durable-de44-slices.md)

A command's `ctx.append_entry(custom_type, data)` keeps the ordinary
meaning on every ordinary durable route (print, JSON, RPC, the SDK, the
terminal and line mode): the ordinary session appends Pi's `custom` entry
to its tree (Pi `appendEntry`), which no request carries, the terminal
draws with the extension's entry renderer and RPC lists. Code:
`ordinary_hooks.py` (`_append_entry`), `ordinary_messages.py`
(`NextTurnMessages.hold_entry`, `storable_entry`),
`DurableProductSession._append_held_entries`, the record in
`native/durable/custom_messages.py` (`pipy.custom-entry`), its display in
`completed_values.py` and `product_binding.display_only`, the editor's
`durable_transcript.py` and RPC's `durable_rpc_tree.py`.

| Part | Durable route | Kept by |
| --- | --- | --- |
| the call | the type checked as the ordinary context checks it, the data made JSON-safe and bounded as the ordinary session makes it (`safe_custom_entry_data`); held on the route until the conversation is idle; returns no entry ID (the record commits after the command) | memory |
| record | one display-only entry of kind `pipy.custom-entry` (`data`: `customType` and `data` when given; no model message), committed on its own once the conversation is idle, before the inputs the command queued and before each later input (also one a concurrent RPC command appends while another commits; the ordinary session appends it when the command runs, before the runs of what it queued) | the entry's commit |
| requests | never carried, as the ordinary tree's `custom` entry (`tests/durable/test_ordinary_custom_entries.py` compares the requests with the ordinary SDK's) | — |
| display | the completed view lists it under `displays`; the editor draws it where it stands with the extension's entry renderer (Pi's `custom` entry as payload: its entry ID, no parent, the epoch timestamp), also when a store is reopened, and nothing without a renderer; print, JSON and line mode show nothing, as the ordinary headless session | the record |
| RPC | `get_tree` and `get_entries` list Pi's `custom` entry (`customType`, `data` when given) at its place; `get_messages` leaves it out | — |

**Recovery.** A record is forgotten before its commit, so none is stored
twice; a committed one is in every reopen, and one not committed when the
process ends is dropped with it, as the held inputs.

**Refused by name.**

- Data a store cannot keep exactly or no UTF-8 writer encodes (an unpaired
  surrogate): `ctx.append_entry` raises `ExtensionCapabilityError` (`custom
  entry data a durable store cannot keep exactly`) before any write,
  reported as the command's failure. Values the ordinary JSON-safe copy
  cannot encode (a `NaN`, an object) are stored as its text, as there.
- A migrated store before its first prompt (its imported history is placed
  by that admission): `extension command: 1 custom entry dropped (a
  migrated session places its imported history with its first prompt)`.

**Differences, documented.**

- `ctx.append_entry` returns no entry ID (the ordinary session returns
  the tree entry's ID), as `ctx.send_message` returns none.
- One appended while a run is admitted or executes (an RPC command beside a
  run) commits after that run; the ordinary tree appends it at once,
  between the run's messages.
- A fork or clone child does not carry it (it copies the model context),
  and a reverse export (DE41) of a store with one refuses `unrepresentable`
  (nothing written), as for a DE44zf record; the ordinary branch copy
  carries the tree entry.

## Trust

Hooks are trusted extension code that runs in the harness process. Native
hands each handler detached copies so that an ordinary edit cannot leak
(see above). It does not defend against a handler that deliberately
mutates live objects: `object.__setattr__` on a frozen value such as the
payload's live `ClientIdentity` is out of scope, and what it changes is the
extension's responsibility.

A `beforeProviderRequest` replacement is detached through the canonical
codec. A replacement holding numbers outside the durable JSON domain (for
example a hook-added tool schema `minimum` beyond 2⁵³) is therefore
reported like a throw and dropped. The previous request is sent.

## HookApi

| Member | Meaning |
| --- | --- |
| `task_id`, `conversation_id` | The asking task and its conversation. |
| `memo(name)` / `memo(name, candidate)` | The task's first-writer memo, shared with the task. With a candidate the first writer wins and every caller gets the stored value; without one, `None` when nothing is stored. |
| `read_signal(token, key)` | The asking task's committed answer under a signal key: `kind` `value` with `value`, `expired`, or `None` while nothing came. |
| `now()` | The scheduler's clock, in milliseconds. |
| `entry(id)` | The committed entry if the task's conversation sees it (fork ancestry included), else `None`. |
| `entries(query, limit, cursor=None)` | Raw history, as `TaskRuntime.entries` ([reads](durable-task-runtime.md#raw-history-entry-reads-de20d)). |

There is no context read (bridge U48): compaction never changes these reads.
Reads run off the line, so a hook sees what is committed when it runs; a
rerun after a crash may see more.

## Replay contract

Hooks are **not exactly-once**. A phase that crashes, is cut off or is
closed after its hooks ran and before the commit that consumes their result
runs every hook again when it resumes.

- **Pure hooks** recompute the same result. Nothing else is needed.
- **Decisions** that a rerun must reproduce (a random choice, a clock read,
  an answer from a remote service) go into `memo(name, candidate)`. The memo
  is committed before the hook returns, so a rerun reads the first writer's
  value. Two contenders in one run also get one value.
- **Tool results.** `afterTool` runs before the receipt commit (for an
  interrupted call recovery stores the result in a second commit when an
  `afterTool` hook is selected, else in the recovery commit as before). After a crash
  in that window a replay-safe tool runs again under its stable call key and
  the hooks see its new result; any other tool ends `interrupted` without
  running again, and the hooks see that result (`call.code` `interrupted`).
- **Effects outside the Session** (a notification, a write to another
  system) happen again on replay. Guard them with a memo key the remote side
  deduplicates, or move them into a task with its own replay policy. Native
  never claims such an effect ran once.

Hook order, per-hook failure reports and the memo a reopened `afterTool`
replays after host death match Pi 1.5.0 on Memory and SQLite.
[Pi comparison](specs/2026-10-19-durable-execution-evidence.md#hook-composition-and-memo-replay)
