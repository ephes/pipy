# DE23 — registry reload and versioned task handover

Target: Pi durable `v1.5.0` (`f9a26365568127461c47a07a37dcb42c140a3ac5`),
`packages/durable/src/harness/{registry,scheduler}.ts` (`#fit`,
`#resolve`, `#progress`, `#failedMigrations`, the registry subscription),
`packages/durable/src/documents.ts` (`migrate`), the tests
`harness-registry` and `harness-registry-reader` and the examples
`09-registry-reload` and `30-reload-and-restart`. Plan row
[DE23 / DE22](2026-10-19-durable-execution-plan.md#milestone-b-complete-scheduling-queues-policies-and-observation),
parity rows P07, P24 and P26, which stay OPEN until the pinned comparison
closes them. Docs: [Reload](../durable-reload.md).

Paths below are relative to `src/pipy_harness/native/durable/`.

| Slice | Scope | Status |
| --- | --- | --- |
| DE23a | `scheduler.py` (registry sync and handover in `scheduler_registry.py`): a scheduler built with an `AgentSource` subscribes to its registry and runs the registry's extension tasks; a publication wakes it. Missing tasks block and run once installed; a run keeps its definition for the running phase and hands over after durable progress to a replacement that can take it (same version, or newer with a migration, which runs at the next reservation); otherwise it keeps running, reported once (`TaskOutdated`). Migration failures are remembered per definition (Task object), so a reinstall does not retry and a new definition does. A displaced definition is released once the runs that use it are joined. | Implemented |
| DE23b | `hooks.py`, `tool_execution.py`, `generation.py`: the tool task's hook source is the scheduler's agent source (registry-bound) instead of the exact running generation definition; a generation's agent must be the scheduler's. Host wrapping of generation phases is allowed again. | Implemented |
| DE23d | `scheduler_registry.py` (`MigrationFailed`, `migration_failed`), `scheduler.py`, `orphan_control.py`: the `migration_failed` host report as Pi's `#resolve` emits it, once per task and definition, on the line before the commit that tried it (reservation and abort), also for a newer definition without `migrate`. No report for document-token migration (Pi throws to the reader). Paired case `migration-failed-report`. | Implemented |
| DE23c | `documents.py`, `tx.py`: document tokens with `migrate` read older stored versions (Pi `checkRecordVersion`/`materializeDocumentValue`), so an extension reinstalled with a newer document version keeps its documents (lazily in memory, a base at the first write or retirement, published whole). | Implemented (no pinned comparison case yet) |

## DE23a acceptance

`tests/durable/test_registry_reload.py` runs over Memory and SQLite:

- **Missing task blocks, then unblocks.** A task whose kind no installed
  extension holds stays pending with inspection reason
  `definition_missing` and runs as soon as its extension is installed.
  After an uninstall a new task blocks again; reinstalling runs it. On
  SQLite a task blocked before a reopen runs on the definition the new
  process installs.
- **Reload during a long phase.** Phase `a` of a three-phase task waits
  while the registry replaces its extension. Phase `a` finishes on the old
  code; phases `b` and `c` run in order on the replacement. A replacement
  of version 2 with a migration migrates once at the handover (checkpoint
  `b`, from version 1). An uninstall, an older replacement or a newer one
  without a migration leave the task running on the old code to its end,
  reported once as `TaskOutdated` (`missing_task`, `task_too_old`,
  `migration_failed`) with the extension that installed the running code.
- **Failed migration retried only for a changed definition.** A failing
  migration runs once; reinstalling the same Task (also after an uninstall,
  and while another extension changes) does not run it again; a new Task
  object with a working migration migrates and completes the task.
- **Old resources released after joined use.** While the phase runs, its
  code stays reachable although the registry replaced it; after the run is
  joined and the registry no longer holds it, the old definition's
  callables are collected.
- A scheduler with an agent source refuses constructor extension tasks and
  the private `install_definition`/`remove_definition` controls; an
  extension task that is not a `Task` is refused at install.

Without the change the test file does not import (`TaskOutdated`, the
`agent` parameter).

Review round 1 (Sol) found nine defects. Seven are covered by cases that
fail without their fix (13 of the 14 new cases fail on the first commit).
Two races have no deterministic regression case: a public abort's binding
consistency is fixed by construction (classification, migration and the
handler come from the one generation the reservation passes through), and
the stale sync by reading the synced snapshot before the registry's under
the guard (registry snapshots only move forward); a round-2 case pins the
invariant that a sync overtaken while it builds keeps the newer one. The
nine: a public abort during a version reload left the root
task pending forever (the abort reservation now resolves and migrates it on
a registry-bound scheduler); a delayed sync could restore an older snapshot
(the snapshot is now read with the synced one); unsubscribing at close
deadlocked with a listener closing the Session (listeners now run outside
the registry lock); the outdated report named the extension of the newest
snapshot rather than the reserved code's (installers now travel with the
definitions); a paused scheduler kept displaced code (the listener now posts
a sync); a Task changed by reflection after install sealed the Session (it
is now captured at install, and one that no longer captures is left out and
reported); a raising listener skipped the scheduler's (every listener now
runs); and a report sink raising `CancelledError` failed the Session.

Review round 2 found four more, each with a case failing without the fix
(except the race invariant above): a Task renamed by reflection after
install ran under the new name, as a built-in or as a duplicate that sealed
the Session (definitions are now bound to the names the snapshot recorded at
publication, `RegistrySnapshot.extension_tasks()`, and a renamed one is
refused and reported); the host wake called an explicitly marked task
waiting for a migrated abort handler inactive (the wake now matches the
registry-bound reservation); and a reported capture error's traceback kept
the displaced definitions alive (it is detached).

Review round 3 (the last for this slice) found that the round-2 rename fix
and traceback detachment were not enough: an unrelated install rebuilt the
snapshot from the live (renamed) Task, and reporting a capture error could
call the exception's own methods or keep the Task through its attributes.
Instead of chasing reflection further, the registry now captures each
declaration once, when a snapshot first publishes it (an invalid one makes
the install raise), and carries the capture forward; the scheduler binds
these captures and never captures or reports at sync. The round-2 rename
and traceback cases are replaced by one case (rename to a built-in, rename
to another kind, invalid version, each followed by an unrelated install)
in which the task runs as published. Round 3 also found that the wake
called an explicit mark that the next reservation would orphan inactive;
it is now active. Both new cases fail without the change. These round-3
fixes were reviewed with DE23b (baseline before them).

## Decisions

- **Built-in definitions stay the constructor's.** Pi's registry holds the
  built-in task definitions; native built-ins need construction inputs
  (provider, workspace, tool registrations), so they keep coming from the
  `TaskScheduler` constructor and the registry only reserves their names.
  The registry's extension tasks are the scheduler's only generic
  definitions; the private DE14b3 publication controls stay for schedulers
  without an agent source, where they keep their idle-only contract.
- **Sync on publication and on read.** The registry listener posts a sync
  to the scheduler's thread and wakes it; the definitions are also brought
  in line with the registry's current snapshot whenever the scheduler reads
  them (reservation, the progress decision, inspection, resolution,
  orphaning, abort admission and the host wake). No line work runs in the
  installer's thread.
- **Reflection.** The registry captures a declaration when it first
  publishes it and keeps that capture; reflection on a published Task
  changes nothing. Construct a new Task for an intentional change (DE14b3
  refuses a changed known source instead).

## DE23b acceptance

`tests/durable/test_tool_hooks.py` over Memory and SQLite:

- **Host wrapping allowed.** A generation whose phases and abort a host
  wrapped, or with an added phase, runs on a scheduler bound to its source:
  the tool task runs the agent's `beforeTool` (the call is blocked, the
  tool never runs). Under DE22 both faulted.
- **One source.** A generation reading an agent faults before any provider
  request on a scheduler without a source; no tool task is created. On a
  scheduler bound to another source, the generation and its tool tasks both
  use that source.
- **Recovery never skips hooks.** On SQLite, a process cut after the tool
  intent and reopened with a scheduler without a source faults the
  recovered tool task without running the tool or a hook.
- **In-flight snapshot.** A `beforeTool` that reloads an extension
  mid-phase: the running call's `beforeTool` and `afterTool` come from the
  old code, the next call's from the new.

The DE22 cases for the exact-definition lookup (a spliced foreign phase, a
foreign callback under many names, a support value equal only in Python,
a tool task with another source) are removed with the lookup: the tool task
no longer recognises definitions. The hook test helpers bind the scheduler
to the fixture generation's source (`generation_support.agent_of`).

## DE23b decision

`define_tool_task` loses its `agent` parameter and `define_generation`
takes `agent=True` instead of a source (no deprecation shim, as pipy has no
users): the scheduler's source is the only agent and hook source, which
is what makes it sound to drop the definition matching and allow host
wrapping. A generation without an agent on a scheduler with one still
offers its seed's tools, and its tool tasks run the scheduler's hooks.

## DE23b review round 1

Sol found six issues, fixed with cases that fail without them: a scheduler
bound to source B ran a recovered tool child under B while its generation
was built with A (the generation now reads the scheduler's source too,
`define_generation(agent=True)`, so there is one source by construction);
the call phase took its registry snapshot after its first read (the
scheduler now takes it as the phase starts, as Pi does); a listed
declaration could be changed by reflection and run (`extension_tasks()`
returns copies); host code running while a new Task was copied inside the
registry lock could lose a nested install (new Tasks are captured before the
lock); and a stale CHANGELOG line. Reinstalling a Task reflected on after
its uninstall captures it again: Task objects are trusted host values, as
hooks are (documented, not fixed).

## DE23b review round 2

Three more, each with a case failing without the fix: a tool routing getter
that installed an extension while a snapshot was built under the lock lost
that install (a registry change now builds its snapshot outside the lock and
publishes only if nothing changed meanwhile, else builds again, at most 100
times); an incoming Task that was already published was captured again (only
unpublished Tasks are captured now, so a replacement reusing a published
Task keeps its published declaration); and every phase of an agent-bound
scheduler pinned the registry snapshot, keeping removed extensions alive
during unrelated long phases (only `pi.generation` and `pi.tool` phases pin
it now).

## DE23b review round 3 (last)

Two findings, both from the round-2 retry: a change refused against a base
that host code changed while the snapshot was built (copying a replacement
uninstalled the extension that held its kind) raised instead of being judged
again; and every retry copied the declarations again, so a declaration whose
copy installs a companion extension retried until the limit. Refusals on a
stale base now retry, and declarations are captured once per change. Both
cases fail without the fix. Per the brief this was the last review round for
the slice; these two fixes are not re-reviewed.

## DE23c work order: document-token migration

Pi 1.5 `documents.ts` (`checkRecordVersion`, `materializeDocumentValue`),
`session/transaction.ts` (`LoadedDocument.storedVersion`/`valueVersion`,
the version base in `#plan`, `holdable`, `publishes`) and `session.ts`
(`#loadDocument`, `snapshot`), with the cases of
`session-checkpoints-migrations.test.ts` ("Session document migrations",
"Session tracker cache across definition versions").

- `define_doc`/`define_doc_family` take `migrate(value, from_version)`
  (callable or `None`). A stored version newer than the token's is refused
  (`has newer version`); an older one without `migrate` is refused
  (`requires migration from version`).
- **Lazy, in memory.** A cold load of an older stored version calls
  `migrate` once with a detached copy and caches the strictly checked
  result (a JSON object, copied) at the token's version, keeping the stored
  version. Read-only access writes nothing; unaccessed documents stay as
  stored. A rejected or raising migration caches nothing and leaves the
  Session usable.
- **Base at first write or retire.** The first commit that acquires the
  document stores a base at the new version, even without edits, and before
  a retirement in the same commit, without consulting `checkpoint_when`;
  later commits write deltas under the policy. A rollback discards the
  edits and keeps the migrated value in memory (no second migration); the
  next commit stores one base with its edits. Such a commit is never held
  (deferred).
- **Root replacement.** The migration-only base is published to commit
  observers with the new version and the whole value, so an observer of the
  older shape replaces its root.
- **Cache by value version.** The cache serves only tokens of the version
  its value has; access with another version reloads from Storage, so an
  older token reads the stored older value while a newer token migrated
  only in memory, and is refused once the newer one stored its base.
- **Native deviation (held changes).** Pi stores a document's held changes
  before such a reload. Native refuses access with another version while
  the document has held (deferred, unstored) changes and names
  `unload_documents()`, which stores them. Held changes exist only on
  deferrable latest/initial conversation documents and opted-in task
  documents.

Acceptance: `tests/durable/test_document_migration.py` over Memory, SQLite
and the reopening backend (sync and async facades), and a Session reopen
over the same SQLite store. Without the change the file fails (no `migrate`
parameter).

## DE23c background

Pi 1.5's document migration
(`session-checkpoints-migrations.test.ts`, `documents.ts`,
`session/transaction.ts` `LoadedDocument.storedVersion`/`valueVersion`) is
more than a version check: a cold load of an older stored version migrates
the value in memory only (read-only access writes nothing); the first write
persists a migration base at the new version (also before a retirement,
without consulting the checkpoint predicate); a rollback discards the
migration with the edits; a watch of the older shape receives the migrated
value as a root replacement; the migration result is strictly checked before
the tracker owns it; and the cache tracks the stored and value versions so
access with another token version reloads. Native today refuses any older
stored version (`tx.py` `_check_version`). This needs its own work order,
tests over Memory, SQLite and reopen, and a pinned comparison case.

