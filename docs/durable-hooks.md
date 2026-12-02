# Durable hooks and replay (DE22)

Extensions installed in the durable [registry](durable-agent.md) can hook the
built-in tasks. A hook runs inside a task phase, off the Session line, and
its result counts only once the commit that consumes it is stored. This page
is the replay guide for extension authors. It follows Pi 1.5.0
`HookRunner`/`HookApi` (pin `f9a26365`). Code:
`src/pipy_harness/native/durable/hooks.py`.
[Work orders](specs/2026-12-02-durable-de22-slices.md)

## Handlers

`Hook(task, handlers)` names a task and maps exact hook names to callables:

```python
Extension("audit", hooks=(Hook("pi.tool", {"afterTool": after_tool}),))
```

A handler gets the hook's arguments, then a `HookApi` and the phase's
`TaskContext`; it may be a function or a coroutine function. A phase asks
the handlers of the conversation's selected extensions in extension order.

| Rule | Behaviour |
| --- | --- |
| A handler raises | The error is reported to the `AgentSource` report sink with the extension's name; the next handler runs. |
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
| `pi.tool` | none yet | `beforeTool`, `afterTool` |
| `pi.compaction` | none | `beforeCompact` |

DE22a delivers the composition kernel and the refusal. A generation with
an agent source checks the `pi.generation` and `pi.tool` hooks in prepare,
so the run faults before any provider request, and before it creates a tool
task that would skip them. The built-in tasks run hooks from DE22b
(`pi.tool`) and DE22c (`pi.generation`); each hook joins the adapted column
in the slice that wires it.

An extension task's hooks are its own contract: any name is accepted and the
task invokes them itself.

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
- **Effects outside the Session** (a notification, a write to another
  system) happen again on replay. Guard them with a memo key the remote side
  deduplicates, or move them into a task with its own replay policy. Native
  never claims such an effect ran once.
