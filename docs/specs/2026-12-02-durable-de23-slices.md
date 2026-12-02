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
| DE23a | `scheduler.py`: a scheduler built with an `AgentSource` subscribes to its registry and runs the registry's extension tasks; a publication wakes it. Missing tasks block and run once installed; a run keeps its definition for the running phase and hands over after durable progress to a replacement that can take it (same version, or newer with a migration, which runs at the next reservation); otherwise it keeps running, reported once (`TaskOutdated`). Migration failures are remembered per definition (Task object), so a reinstall does not retry and a new definition does. A displaced definition is released once the runs that use it are joined. | Implemented |
| DE23b | `hooks.py`, `tool_execution.py`, `generation.py`: the tool task's hook source is the scheduler's agent source (registry-bound) instead of the exact running generation definition; a generation's agent must be the scheduler's. Host wrapping of generation phases is allowed again. | Open |
| DE23c | `documents.py`, `tx.py`: document tokens with `migrate` read older stored versions (Pi `checkRecordVersion`/`materializeDocumentValue`), so an extension reinstalled with a newer document version keeps its documents. | Open |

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

## Decisions

- **Built-in definitions stay the constructor's.** Pi's registry holds the
  built-in task definitions; native built-ins need construction inputs
  (provider, workspace, tool registrations), so they keep coming from the
  `TaskScheduler` constructor and the registry only reserves their names.
  The registry's extension tasks are the scheduler's only generic
  definitions; the private DE14b3 publication controls stay for schedulers
  without an agent source, where they keep their idle-only contract.
- **Sync on read.** The registry listener only wakes the scheduler. The
  definitions are brought in line with the registry's current snapshot when
  the scheduler reads them on the Session line (reservation, the progress
  decision, inspection, resolution, orphaning, abort admission and the host
  wake), so no line work runs in the installer's thread.
- **Reflection.** A Task object the scheduler already captured keeps its
  captured declaration when it is published again; construct a new Task for
  an intentional change (as DE14b3, which refuses it instead).
