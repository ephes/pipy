# Durable registry and agent configuration (DE21)

A durable host installs **extensions** in an application-owned registry. Each
conversation stores its **agent** in a `pi.agent` document; resolving that
document against a registry snapshot and the host settings gives the model,
thinking level, tools and system sections a task phase works with. The shape
follows Pi 1.5.0 `harness/registry.ts` and `harness/agent.ts` (pin
`f9a26365`). Code: `src/pipy_harness/native/durable/{registry,agent,agent_settings}.py`.
[Work orders](specs/2026-12-02-durable-de21-slices.md) ·
[Context](durable-context.md)

## Registry

`Registry.install(extension)` replaces an installed extension of the same name
at its position, or appends it. `uninstall(extension_or_name)` matches the
name. Each change builds the next immutable `RegistrySnapshot` and only then
publishes it and calls the listeners registered with `subscribe` (which
returns the unsubscribe; one callback object is registered once, as in Pi's
listener set). An invalid change raises and publishes nothing; earlier
snapshots never change. A tool registration is a frozen dataclass with a
`name` string, `callers` (`None` or a tuple of the exact strings `model` and
`tools`) and a bool `deferred`; a snapshot captures these routing values when
it is built (a wrapped tool's when it is wrapped), and an extension's tools,
sections, wraps, tasks and hooks are tuples, so an old snapshot keeps
offering what it offered. Wrapper targets and hook task names are exact strings. Extension,
tool, task and stored names compare by UTF-16 identity, as Pi compares
JavaScript strings.

An `Extension` has a `name`, `tools`, `sections`, `wraps` (`WrapTool`,
`WrapSection`), `tasks` and `hooks`. The registry refuses:

| Definition | Refusal |
| --- | --- |
| Two tools of one extension with one name | "Extension x has two tools named read" |
| Two sections of one extension with one key | "… has two sections with key a" |
| A section key not matching `[a-z][a-z0-9_-]*` | `TypeError` |
| The section key `instructions` | reserved for the agent's instructions |
| A task named `pi.generation`, `pi.tool` or `pi.compaction`, or a name another extension's task holds | "Task … of extension … is already installed" |

The check runs on the state after a replacement, so reinstalling the extension
that holds a task name is valid. Task names compare by UTF-16 identity, as
task definitions do. The built-in names hold no definition in the registry;
native publishes task definitions through `TaskScheduler.install_definition`
until DE23 feeds the registry's tasks to the scheduler.

## The `pi.agent` document

`pi.agent` is a rewindable conversation document whose forks start from the
agent at their fork entry (`asOf`). Its fields use Pi's names:

| Field | Meaning |
| --- | --- |
| `model` | `{provider, modelId}`; absent until configured. |
| `thinkingLevel` | `off` (default), `minimal`, `low`, `medium`, `high`, `xhigh`. |
| `extensions` | A list selects exactly; `{add, remove}` edits the default selection. |
| `tools` | Enabled tools: a list selects exactly, `{remove}` drops names; absent enables all. |
| `modelTools` | Offered to the model: a list selects exactly; `{remove, add}` drops names and loads deferred tools. |
| `instructions`, `cwd`, `maxTurns` | Instructions render as the last section; `maxTurns` is an integer 1 or more. |

`configure(tx, conversation_id, AgentChange(...))` applies one change in a
`Session.commit` (`aconfigure` in a `Session.acommit`): a value replaces the
field, `None` clears it, and an omitted field stays. Lists are lists or tuples
of exact string names or of objects with a string `name`; mappings, sets and
`str` subclasses are refused. The whole change is validated before the
document is opened, so a refused change, even one caught inside the commit,
neither writes nor creates `pi.agent`.
`add_tool_names(draft, names)` (any ordered sequence of names) is Pi's
`addTools` for a tool round: a `tools`
list gains the names, `{remove}` loses them, and `modelTools` gains them (in
its list, or in the `add` of its edit, which loads deferred tools). It works by
name, so a tool that is not registered now is offered once it is again.
`copy_owner_agent(tx, conversation_id, owner)` gives a new task-owned
conversation a copy of its owner's agent; an ownerless one starts empty.

## Resolution

`resolve_agent(state, snapshot, settings, report)` takes the stored value or
a draft of it:

1. **Extensions.** The stored list, or the default (the settings'
   `extensions`, else every installed one) edited by `add`/`remove`.
   Duplicates keep their first position; uninstalled names are skipped and
   resolve again once installed. An old extension object stands for its name.
2. **Tools and sections.** The selected extensions' in order; a later same
   name replaces an earlier one in place.
3. **Wrappers.** Every wrapper of the selected extensions, in order, wraps
   its current target. One that raises, renames its target or returns a
   mutable tool drops it and is reported with its extension's name; one
   without a target does nothing.
4. **Callers and filters.** `tools` filters the composed tools to the
   enabled ones. The model may call a tool whose `callers` is unset or
   includes `model`; other tools may call one whose `callers` is unset or
   includes `tools` (`callable`). `modelTools` narrows the model's offer and
   cannot bring back a tool `tools` disabled. Deferred tools are not offered
   until loaded; loaded ones follow in load order. The model-callable deferred
   tools not offered (by object identity) are listed as `deferred`.
5. **Instructions.** Rendered last as the `instructions` section, never
   wrapped.

`agent_hooks(agent, task_name)` lists the selected extensions' handlers for a
task in extension order (composition is DE22). `section_extension` and
`tool_extension` name the last selected extension that provides or wraps a
section or tool, which is the one a failure is reported for.

## Host settings

`resolve_settings(HarnessSettings(...))` puts every field over its Pi default
(`retry` 3 retries from 2 s up to 60 s, compaction reserves, progress intervals
of 100 ms, `persistWithinMs` 1 s, parallel tool execution, one-at-a-time
queues, 10-minute retentions, `afterFailedRun` keep, restart limit 5). Object
fields merge field by field, and a field given as `None` keeps its default.
`current_settings(source)` returns a getter: a fixed value resolves once, and
a getter is called again at every read, so a host can change settings between
requests.

## Not yet wired

Generation and tool tasks still take their model, tools and prompt from the
task's request seed and the construction-time catalog (DE21c).
