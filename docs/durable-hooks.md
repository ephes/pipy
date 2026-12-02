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
| A handler raises | The error is reported to the `AgentSource` report sink with the extension's name; the next handler runs. A hook may define its own rule instead: a throwing `beforeTool` blocks the call and is not reported (Pi). |
| A handler raises while the invocation is cancelled | The error propagates and ends the phase. Nothing the hooks decided is committed. |
| `asyncio.CancelledError` | Always propagates. |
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
| `pi.generation` | none yet | `beforeRequest`, `beforeProviderRequest`, `afterResponse`, `onYield`, `afterTools`, `afterRun` |
| `pi.tool` | `beforeTool`, `afterTool` | none |
| `pi.compaction` | none | `beforeCompact` |

A generation with an agent source checks the `pi.generation` and `pi.tool`
hooks in prepare, so the run faults before any provider request, and
checks the `pi.generation` hooks again before a recovered request or poll
is dispatched; a tool task checks its hooks at the start of each phase. A
registry change before recovery therefore cannot slip one in. `pi.generation` hooks follow in
DE22c.

A host passes the same `AgentSource` to `define_generation` and
`define_tool_task`. A tool task built without one runs no hooks, so a
generation whose agent selects `pi.tool` hooks refuses in prepare (before
any request) unless some tool task definition took its source. The check
proves the source was given to a tool task definition, not that the
scheduler runs that definition.

An extension task's hooks are its own contract: any name is accepted and the
task invokes them itself.

## Tool hooks (DE22b)

`beforeTool(call, api, context)` runs after the arguments are validated and
before the intent is committed. It may return `None` or exactly one of
`{"block": reason}` (a string) and `{"arguments": {...}}` (an object). The
first block wins and later handlers do not run; otherwise each replacement
is what the next handler sees. A handler that raises or returns anything
else (`{}`, `{"block": None}`, two keys) blocks with its error text. A block
reason is cut to 16,384 characters so the blocked result stays storable. The
remaining arguments are validated again; refused ones settle
`invalid_arguments` without running the tool. A blocked call settles the
error result `Tool call blocked: <reason>` with details `{"code": "blocked"}`.

`afterTool(call, result, api, context)` runs on every result the tool task
writes, before the commit that stores its receipt: the result of an executed
call (failures included) and the error results for `invalid_arguments`,
`blocked`, `interrupted` and `restart_limit`. `call` is a `ToolHookCall` with
`id`, `name`, `arguments` and `code`, which names the Harness's result
(`None` for one the tool returned). A handler returns `None`, a
`ProductContent` or an `AgentToolResultTransform`, applied as the ordinary
loop's `transform_tool_result` applies a policy's. Every handler (of both
tool hooks) gets detached copies of the call and the result, so it changes
the stored result only through its return value. A transform the stored
output cannot hold (an interrupted or failed ending keeps an error result)
is reported and the previous result is kept. The stored receipt, the result
entry and the next request carry the transformed result.

At the restart limit the hooks run on the `restart_limit` result; once the
task was cut off more often than that they do not run, since they may be
what cuts it off (Pi `salvageable`).

Native deviations: Pi writes the `tool_unavailable` result in the tool task;
native writes it in the generation's round admission, so `afterTool` does not
see it. An aborted tool task stores no new result (only one already stored
is appended), so no `afterTool` runs at an abort. Pi carries the result's
code in its diagnostics; native passes it as `call.code`.

## HookApi

| Member | Meaning |
| --- | --- |
| `task_id`, `conversation_id` | The asking task and its conversation. |
| `memo(name)` / `memo(name, candidate)` | The task's first-writer memo, shared with the task. With a candidate the first writer wins and every caller gets the stored value; without one, `None` when nothing is stored. |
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
