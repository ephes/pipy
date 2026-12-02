# Durable registry reload and task handover (DE23)

A host reloads extension code by installing a new extension object under the
same name in its [registry](durable-agent.md). This page says what running
and stored work does when that happens. It follows Pi 1.5.0
`harness/scheduler.ts` and the example `30-reload-and-restart` (pin
`f9a26365`). Code: `src/pipy_harness/native/durable/scheduler.py`, with
the registry sync and the handover in `scheduler_registry.py` (also
`TaskOutdated`).
[Work orders](specs/2026-12-02-durable-de23-slices.md) ·
[Cold migration](durable-task-migration.md)

## The scheduler runs the registry's tasks (DE23a)

`TaskScheduler(session, definitions, agent=AgentSource(registry, ...))`
binds the scheduler to the host's agent source, as Pi's Harness has one
registry. The registry's extension tasks are then the scheduler's generic
task definitions. The built-in definitions (`pi.generation`, `pi.tool`,
`pi.compaction`) still come from `definitions`, since native builds them
with construction inputs; the registry reserves their names. Such a
scheduler refuses other constructor definitions and the private
`install_definition`/`remove_definition` controls.

Every registry publication wakes the scheduler: the listener posts a sync
of the definitions with the registry's current snapshot to the scheduler's
thread and kicks it. The scheduler syncs again whenever it reads its
definitions (a reservation, the decision after a phase, inspection,
resolution, orphaning and abort admission, and the host wake); a sync never
replaces a newer one.

| Situation | What happens |
| --- | --- |
| No installed extension holds the task's kind | The task waits, blocked (`definition_missing` in inspection), and runs once an extension installs it. Uninstalling and reinstalling an extension is the same. |
| A newer definition with a migration | The next reservation migrates it ([cold migration](durable-task-migration.md)). |
| The migration fails | The failure is remembered for that definition. Reinstalling the same Task object (in a new extension object, after an uninstall, or while other extensions change) does not migrate again; a new Task object does. A fresh process tries its own definition. |
| An older definition, or a newer one without a migration | The task waits, blocked, as in cold migration. |

Stored choices are names: a reopened process binds the stored tasks to
whatever its registry installs, so a task that was blocked before the
restart runs once the new process installs its extension.

## Running work keeps its code

A phase that started keeps the definition it was reserved with until it
returns, whatever the registry publishes meanwhile. After the phase's
durable progress commit, the scheduler compares the definition it ran with
the registry's current one for the kind:

- **The same definition:** the next phase runs on it.
- **A replacement that can take the task** (the same version, or a newer
  one with a migration not known to fail): the run hands over. The task is
  written back as pending in the decision commit, and the next reservation
  runs its next phase on the replacement, migrating a newer one first. The
  phases keep their order: none runs twice and none is skipped.
- **No replacement that can take it** (uninstalled, older, or newer without
  a migration): the run keeps going under the old definition to its end.
  The agent source's report sink gets one `TaskOutdated` error for that
  replacement (its `reason` is `missing_task`, `task_too_old` or
  `migration_failed`, with the extension that installed the running code),
  not one per phase. Once the run ends, the next reservation treats the task
  as blocked.

An abort handler runs to its end on the definition it was reserved with. A
task marked for abort while its run finished on replaced code runs the
abort handler of the registry's current definition, migrated first when it
is newer (Pi resolves an abort reservation like any other); classification,
migration and the handler come from one set of definitions.

The registry captures each task declaration when a snapshot first publishes
it (an invalid one makes the install raise) and carries that capture
forward to later snapshots. Reflection on an installed Task object (a new
name or version) therefore changes nothing the scheduler runs; construct a
new Task and install it to change a definition. The declarations a
snapshot lists (`extension_tasks()`) are copies. A registry change builds
its next snapshot outside the registry lock (capturing only Tasks not yet
published, each at most once per change, and reading tool routing) and
publishes it only if no other change landed meanwhile, else builds and
validates again on the newer state; so host code that runs while a snapshot
is built, even code that changes the registry, is never overwritten, and a
change refused against a state that changed meanwhile is judged again.

Task objects are trusted host values, as hooks are
([trust](durable-hooks.md#trust)): a Task uninstalled and later reinstalled
is captured again, so reflection on it in between (an `object.__setattr__`
on a frozen Task) is the host's responsibility.

## Old code is released after joined use

The scheduler holds a displaced definition only while a run that uses it
is in flight (and, for a failed migration, while that failure is
remembered). Once the run is joined, nothing the scheduler holds keeps the
old extension's callables alive, so a reloaded module can be collected. The
scheduler syncs on every publication on its own thread, so this holds for a
paused scheduler too.

The host wake counts a task explicitly marked for abort as active when the
next reservation would settle it: one waiting for a migrated abort handler
and one the replacement cannot take (it is orphaned).

## Tool hooks follow the scheduler's source (DE23b)

The scheduler's agent source is also where tool tasks find their hooks
([hooks](durable-hooks.md)): not through the `pi.generation` definition the
scheduler runs, so a host may wrap a generation's phases again. A generation
built with `agent=True` reads the same source. The scheduler takes the
registry snapshot of each generation and tool phase as the phase starts; a reload during the phase
applies from the next one (the next call's), so one call's `beforeTool` and
`afterTool` come from the same code.

