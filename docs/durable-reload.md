# Durable registry reload and task handover (DE23)

A host reloads extension code by installing a new extension object under the
same name in its [registry](durable-agent.md). This page says what running
and stored work does when that happens. It follows Pi 1.5.0
`harness/scheduler.ts` and the example `30-reload-and-restart` (pin
`f9a26365`). Code: `src/pipy_harness/native/durable/scheduler.py`, with
the registry sync and the handover in `scheduler_registry.py` (also
`TaskOutdated` and `MigrationFailed`).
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
  The Session's `on_report` sink gets one `task_outdated` report for that
  replacement (its `reason` is `missing_task`, `task_too_old` or
  `migration_failed`, its `error` a `TaskOutdated`, with the extension that
  installed the running code), not one per phase
  ([Reports](durable-reports.md)). Once the run ends, the next reservation treats the task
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

Handover, refused versions, a failing handover migration across reopen and
lazy document migration match Pi 1.5.0 on Memory and SQLite, and so do
blocked tasks that run once reinstalled and orphaning versus abort handlers.
[Reload comparison](specs/2026-10-19-durable-execution-evidence.md#reload-handover-and-document-migration) ·
[Reinstall comparison](specs/2026-10-19-durable-execution-evidence.md#definitions-across-reinstall-and-reopen)

## Failed migrations are reported

When a pending task's stored state cannot be migrated to its newer
definition, the scheduler remembers the failure for that task and
definition (Task object) and reports it once to the Session's `on_report`
sink: a `migration_failed` report with the task (`id`, `kind`,
`conversation_id`) and the extension that installed the definition. Its
`error` is the exception `migrate` raised itself, not wrapped, with its
traceback detached so a kept report does not keep the scheduler's frames
alive. For a newer definition without `migrate` (or a `migrate` that
returned no usable value) the error is a `MigrationFailed` with Pi's
message (`Task <kind> version <n> has no migration from <m>`). The task stays
blocked with inspection reason `migration_failed`.

As in Pi 1.5.0 (`migration_failed` from the scheduler's `#resolve`), the
report goes out where the migration was tried: in the reservation pass,
before the commit that pass makes, or in an abort that then orphans the
task in its mark commit. A commit observer therefore sees the report before
that commit. The sink runs on the Session line, so it cannot call the
Session (`ReentrantSessionCall`); an error it raises is ignored. Reinstalling
the same Task, or another extension changing, does not report again; a new
Task object or a new process tries the migration again and reports again.
A failing document-token migration is not reported: as in Pi, it fails the
read or commit that loads the document. A scheduler without an agent source
remembers the failure but has no sink to report to. A built-in kind
(`pi.generation`, `pi.tool`) of another version keeps its native refusal
(`definition_version_mismatch` in inspection) and is not reported.
[Comparison](specs/2026-10-19-durable-execution-evidence.md#migration-failure-report)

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

## Documents migrate lazily (DE23c)

An extension reinstalled with a newer document version keeps its documents
when its token has a `migrate` callback (`define_doc(..., migrate=...)`,
also `define_doc_family`; Pi `migrate(value, fromVersion)`). Code:
`documents.py`, `tx.py`.

- A stored version newer than the token's is refused (`has newer version`);
  an older one without `migrate` too (`requires migration from version`).
- A cold load of an older version calls `migrate` once with a detached
  copy of the stored value and its stored version. The result must be a
  JSON object; it is copied and cached at the token's version. A rejected
  or raising migration caches nothing. Reading writes nothing, and
  documents no one accesses stay as stored.
- The first commit that acquires the migrated document stores a base at the
  new version, even without edits and before a retirement in the same
  commit, without asking `checkpoint_when`; later commits write deltas under
  the policy. A failed commit keeps the migrated value in memory, so the
  next commit stores one base with its edits. Such a commit is never held
  (deferred).
- Commit observers get the migration base as a change at the new version
  with the whole value, so an observer of the older shape replaces its
  root.
- The cache serves only tokens of its value's version. Another version
  reloads from Storage: an older token reads the older stored value while a
  newer token migrated only in memory, and is refused once the newer one
  stored its base.
- The first built-in document with a migration is `pi.usage` version 2
  (P19u, `usage_ledger.py`): version 1 spelled the counters `cache_read`,
  `cache_write`, `total_tokens` and `cache_write_1h`; the migration gives
  Pi's `cacheRead`, `cacheWrite`, `totalTokens` and `cacheWrite1h`. The
  committed-only projection (`completed_values.capture`) migrates an older
  version in memory the same way.
  [Work order](specs/2026-12-08-durable-p19u.md)
- **Native deviation.** While a document has held (deferred, unstored)
  changes, access with another version is refused and names
  `unload_documents()`, which stores them. Pi stores the held changes before
  it reloads.

## Watching before loading (DE32b5)

A host that loads extensions or other resources from files watches them
through its environment first and loads second
([watches](durable-env.md#watches-de32b5)): `env.watch` returns only once
coverage is established, so an edit made while the host loads is either
in what it loaded or reported afterwards. On a reported path the host
loads again and installs the new extension object under the same name,
which this page's rules then apply to; on `overflow` it loads everything
again. Watches are host state: after a restart the host watches again
before loading, which also picks up what changed while it was down.
