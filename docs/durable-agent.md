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
listener set). Listeners run after the registry lock is released, so one may
unsubscribe or close what subscribed; a listener that raises does not keep
the later ones from running, and the first error is raised from the change
after all ran. An invalid change raises and publishes nothing; earlier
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
| An empty section key, or a tagged section's key not matching `[a-z][a-z0-9_-]*` (an untagged one is free text) | `TypeError` |
| The section key `instructions` | reserved for the agent's instructions |
| A task named `pi.generation`, `pi.tool` or `pi.compaction`, or a name another extension's task holds | "Task … of extension … is already installed" |

The check runs on the state after a replacement, so reinstalling the extension
that holds a task name is valid. Tool names are checked again on the routing
values the snapshot captures, so a computed name that changes after
validation cannot publish two tools of one name (a registration listed
twice is captured once). An extension object the previous snapshot published
keeps the routing captured then, so installing or uninstalling another
extension never re-reads, or refuses because of, a retained one; a new
extension sharing a registration with a retained one routes it as captured. Task names compare by UTF-16 identity, as
task definitions do. The built-in names hold no definition in the registry.
A scheduler built with an agent source runs the registry's extension tasks
and follows its reloads ([reload](durable-reload.md), DE23); an extension
task must be a valid `Task` declaration when it is installed; the snapshot
that first publishes it captures it, and later snapshots carry that capture
(`RegistrySnapshot.extension_tasks()`).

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
| `compaction` | This conversation's [compaction settings](durable-compaction.md#policy) over the host's (Pi 1.12): `enabled`, `reserveTokens`, `keepRecentTokens`, `backgroundTokens` and `modelOverrides`. Token counts are integers 0 or more; a change replaces the stored settings as a whole. |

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
   Tool tasks resolve each call against the same lists at execute time
   (DE24e1): a model-issued call among the offered tools, a nested call
   among `callable` ([Tools](durable-tools.md#execute-time-resolution-and-registry-tools-de24e1)).
5. **Instructions.** Rendered last as the `instructions` section, never
   wrapped.

`agent_hooks(agent, task_name)` lists the selected extensions' handlers for a
task in extension order; [hooks](durable-hooks.md) compose them (DE22). `section_extension` and
`tool_extension` name the last selected extension that provides or wraps a
section or tool, which is the one a failure is reported for.

Replacing an extension keeps its position and its wrappers, and an
uninstalled name stays in a stored selection and resolves again on
reinstall, as in Pi 1.5.0 across SQLite reopen.
[Pi comparison](specs/2026-10-19-durable-execution-evidence.md#registry-changes-over-stored-agents)

## Host settings

`resolve_settings(HarnessSettings(...))` puts every field over its Pi default
(`retry` 3 retries from 2 s up to 60 s, compaction reserves, progress intervals
of 100 ms, `persistWithinMs` 1 s, parallel tool execution, one-at-a-time
queues, 10-minute retentions, `afterFailedRun` keep, restart limit 5). Object
fields merge field by field, and a field given as `None` keeps its default.
`current_settings(source)` returns a getter: a fixed value resolves once, and
a getter is called again at every read, so a host can change settings between
requests.

## Generation reads the agent (DE21c)

`define_generation(..., agent=True)` makes each prepare phase read the
conversation's agent (`generation_agent.py`) through the agent source of the
scheduler that runs it, `TaskScheduler(..., agent=AgentSource(registry,
settings))` (DE23b; wrapper and section failures go to the Session's
`on_report`, see [reports](durable-reports.md)); its tool tasks take their hooks from the same
source ([hooks](durable-hooks.md)). On a scheduler without a source the
generation faults before any provider request:

1. **Snapshot boundary.** The scheduler takes the phase's registry snapshot
   as the phase starts (Pi's phase snapshot); the phase resolves the host
   settings (a value or a getter, read once) at its start. A
   registry or settings change during the phase affects the next prepare.
   The request phase resolves the agent again (one more snapshot and
   settings read) to check its hooks before dispatch, and so does each tool
   task phase that runs hooks ([hooks](durable-hooks.md)).
2. **Live read.** The `pi.agent` document is read in the prepare's first
   commit, together with the context; a `configure` committed later belongs
   to the next prepare.
3. **Sections and tools.** The agent's sections render against the sections
   the transcript shows; a failing section keeps its shown text and is
   reported with the extension that provides or wraps it. The offered tools
   are the agent's model-offered tools that the task's seed authorizes with
   the same model-visible declaration (registry metadata such as a prompt
   snippet or schema mode does not matter; the request keeps the seed's
   definition). Tools the transcript already shows keep the order it shows
   them in; the others follow in the agent's order. The seed is the construction-time authority: a
   configuration can narrow a request but never offer a tool the seed does
   not authorize.
4. **`pi.system` entries.** The planned entries (DE20b) are appended in a
   commit that reads the context again. When another commit changed the
   context since the sections rendered, they render again on the fresh
   context (up to three renders; a failed section always keeps the text
   that the writing commit's context shows), so a reset or an updated
   section is never overwritten with text from before it. When the context
   moved during the third render too, the generation ends `failed` with
   reason `context_changed` ("The conversation changed while the agent's
   sections rendered") and writes no entry: rendering until the context
   settles would be unbounded. The run ends through the failed-run path,
   and an operator may retry the generation. A reset that leaves nothing to
   answer ends the run (`nothing_to_answer`) before any entry or provider
   call. The request is derived from the context including those
   entries, so its system prompt is their replay and its tools are exactly
   the offered ones. Tools that earlier system messages declared and this
   request does not offer are hidden from the provider projection, and an
   earlier declaration of an offered tool that differs from its current one
   is replaced in place by the current one in the request's system messages,
   so the replay keeps its order. After a head marker with no `pi.system`
   entry following it, the baseline omits only earlier `pi.system` entries,
   as Pi's planner does (a deliberate Pi-parity choice): an application
   entry in range that carries a system message keeps its tool declarations.
   When those list offered tools in another order than the agent, the
   request sends the tools in the order the entries show them; tools they
   do not show follow in the agent's order. An agent that yields no
   system messages sends an empty prompt, never the seed's.
   The agent path reads, renders and appends on a linked operator retry's
   run cut (DE19c), ready for when product stores (the only ones with runs)
   pass an agent source, which they do not yet: the entries the agent sees
   and the request is derived from are those up to the run's placement
   boundary plus the retry chain's own, and the
   appended entries carry the generation's task ID, which the cut admits.
   Unlike Pi, the entries are committed one commit before the request
   checkpoint: the request snapshot needs their stored records, and the
   provider settings are prepared outside a transaction in between. A crash
   in that gap re-renders on a context that already holds the entries, so
   the plan appends only what changed.
5. **Prepared requests are fixed.** The request checkpoint keeps the request
   snapshot with its tools and cutoff. A `configure` while the request is in
   flight changes only the next prepare; a call to a tool the request did not
   offer settles `tool_unavailable` ("Tool is not available"). The
   scheduler's tool admission checks the round's children against that saved
   request and checks that every tool it offers is one the task input grants
   with the same model-visible declaration.

A configured `model` must equal the generation's own provider and model:
native construction has no host model getter yet, so another model faults
the task before any provider call (Pi ends the run with "no model"). The
agent's thinking level, `cwd` and `maxTurns` are stored but not applied.
The planned entries are committed before the request checkpoint, because
the request is derived from their stored records; a preparation that fails
after that commit leaves them in the transcript, and the next prepare plans
from them (Pi appends them in the checkpoint's commit). Tool tasks still
execute the construction-time registrations and do not
re-resolve the agent at execute time; product sessions do not pass an agent
source yet. These are open in the [work orders](specs/2026-12-02-durable-de21-slices.md).
