// Run from the Pi 1.12.0 snapshot root. Pi-derived MIT (c) 2025 Mario Zechner.
// See tests/fixtures/durable/UPSTREAM-LICENSE.txt.
// harness-blocked and harness-tasks-recovery "blocked tasks" on Node SQLite:
// a task without a definition across reopen, uninstall and reinstall, a
// record newer than its definition, a failed migration across processes, and
// abort marks that orphan a task without a definition but run the abort
// handler of an installed one, before and after reopen.
import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import type { JsonValue } from "@earendil-works/chord";
import { createRegistry, defineTask, type Registry, type TaskId, type Wake } from "@earendil-works/pi-durable";
import { openNodeSqliteStorage } from "./packages/durable/src/storage/sqlite/node.ts";
import { addTask } from "./packages/durable/test/harness-support.ts";
import { context, flush } from "./packages/durable/test/session-support.ts";
import { aborted, abortedWith, completed, deferred, eventually, openTasks } from "./packages/durable/test/task-support.ts";

type Step = { phase: "run" };
const aborts: string[] = [];

function versioned(name: string, version: number, result: string,
  migrate?: (input: JsonValue, checkpoint: JsonValue, fromVersion: number) => { input: null; checkpoint: Step }) {
  return defineTask<null, Step, JsonValue>({
    name, version, initial: () => ({ phase: "run" }),
    phases: { run: (_task, runtime, ctx) => runtime.commit(() => completed(result), ctx) },
    abort: async (_task, runtime, ctx) => {
      aborts.push(`${result}:abort`);
      await runtime.commit(() => abortedWith(result), ctx);
    },
    ...(migrate === undefined ? {} : { migrate }),
  });
}

async function open(path: string, registry: Registry = createRegistry()) {
  const wakes: Wake[] = [];
  const opened = await openTasks(await openNodeSqliteStorage(path), [], {
    registry, onWake: wake => { wakes.push(wake); },
  });
  const graph = await opened.harness.watchTaskGraph(context);
  graph.start(async () => {});
  const blocked = (id: TaskId) => graph.value.tasks[String(id)]?.blocked ?? null;
  const close = async () => { await graph.stop(); await opened.harness.close(context); };
  return { ...opened, wakes, blocked, close };
}

type Opened = Awaited<ReturnType<typeof open>>;

async function create(opened: Opened, task: ReturnType<typeof versioned>) {
  const root = await opened.harness.root(context);
  return root.commit(tx => tx.createTask(task, null, { ownership: { kind: "conversation" } }), context);
}

async function view(opened: Opened, id: TaskId) {
  const stored = (await opened.harness.getTask(id, context))!;
  return {
    version: stored.version, state: stored.state,
    abortRequested: stored.abortRequested ?? false, blocked: opened.blocked(id),
  };
}

const reports = (opened: Opened) => opened.infos.map(info => info.kind);

/** Blocked without a definition, across reopen; installing, uninstalling and reinstalling. */
async function reinstallAcrossReopen(path: string) {
  const Missing = versioned("test.missing", 1, "v1");
  let opened = await open(path);
  const first = await create(opened, Missing);
  opened.harness.resume();
  await eventually(() => opened.blocked(first) === "missing_task");
  await eventually(() => !opened.harness.wake().active);
  const before = { task: await view(opened, first), wake: opened.harness.wake() };
  await opened.close();

  const registry = createRegistry();
  opened = await open(path, registry);
  opened.harness.resume();
  await eventually(() => opened.blocked(first) === "missing_task");
  await eventually(() => !opened.harness.wake().active);
  const reopened = { task: await view(opened, first), wake: opened.harness.wake() };
  const late = addTask(registry, Missing, "late");
  await eventually(() => opened.blocked(first) === null);
  await eventually(() => opened.wakes.some(wake => wake.active));
  const installed = { task: await view(opened, (await opened.harness.waitForTask(first, context)).id) };

  late.dispose();
  const second = await create(opened, Missing);
  await eventually(() => opened.blocked(second) === "missing_task");
  const uninstalled = { task: await view(opened, second) };
  addTask(registry, Missing, "late");
  await opened.harness.waitForTask(second, context);
  const reinstalled = { task: await view(opened, second), reports: reports(opened) };
  await opened.close();
  return { before, reopened, installed, uninstalled, reinstalled };
}

/** A record stored by a newer version waits until a fitting definition is installed. */
async function newerRecordWaits(path: string) {
  const registry = createRegistry();
  addTask(registry, versioned("test.versioned", 1, "old"), "jobs");
  const opened = await open(path, registry);
  const id = await create(opened, versioned("test.versioned", 2, "new"));
  opened.harness.resume();
  await eventually(() => opened.blocked(id) !== null);
  const waiting = await view(opened, id);
  addTask(registry, versioned("test.versioned", 2, "new"), "jobs");
  await opened.harness.waitForTask(id, context);
  const done = { task: await view(opened, id), reports: reports(opened) };
  await opened.close();
  return { waiting, done };
}

/** A failed migration is not retried for the same definition, is tried again by a new process, and a fixed one runs. */
async function failedMigrationAcrossProcesses(path: string) {
  let opened = await open(path);
  const id = await create(opened, versioned("test.versioned", 1, "v1"));
  await opened.close();

  let failures = 0;
  const failing = versioned("test.versioned", 2, "v2", () => { failures++; throw new Error("cannot migrate"); });
  let registry = createRegistry();
  addTask(registry, failing, "jobs");
  opened = await open(path, registry);
  opened.harness.resume();
  await eventually(() => opened.blocked(id) === "migration_failed");
  addTask(registry, versioned("test.other", 1, "other"), "other");
  await flush();
  const failed = { task: await view(opened, id), failures, reports: reports(opened) };
  await opened.close();

  registry = createRegistry();
  addTask(registry, failing, "jobs");
  opened = await open(path, registry);
  opened.harness.resume();
  await eventually(() => failures === 2 && opened.blocked(id) === "migration_failed");
  const nextProcess = { task: await view(opened, id), failures, reports: reports(opened) };
  const migrations: number[] = [];
  addTask(registry, versioned("test.versioned", 2, "v2", (_input, checkpoint, fromVersion) => {
    migrations.push(fromVersion);
    return { input: null, checkpoint: checkpoint as Step };
  }), "jobs");
  await opened.harness.waitForTask(id, context);
  const fixed = { task: await view(opened, id), migrations, failures };
  await opened.close();
  return { failed, nextProcess, fixed };
}

/** Abort marks: orphaned without a definition, the abort handler with one. */
async function orphanOrAbort(path: string) {
  aborts.length = 0;
  const Kept = versioned("test.kept", 1, "kept");
  const Gone = versioned("test.gone", 1, "gone");
  const registry = createRegistry();
  addTask(registry, Kept, "kept");
  let opened = await open(path, registry);
  // Marked before scheduling runs.
  const blockedId = await create(opened, Gone);
  const keptId = await create(opened, Kept);
  const marks = { blocked: await opened.harness.abortTask(blockedId, context),
    kept: await opened.harness.abortTask(keptId, context) };
  const atMark = { blocked: await view(opened, blockedId), kept: await view(opened, keptId) };
  opened.harness.resume();
  await opened.harness.waitForTask(keptId, context);
  const settled = { blocked: await view(opened, blockedId), kept: await view(opened, keptId), aborts: [...aborts] };

  // Marked while running, definition removed meanwhile: orphaned, no handler.
  const reached = deferred();
  const Vanishing = defineTask<null, Step, null>({
    name: "test.vanishing", version: 1, initial: () => ({ phase: "run" }),
    phases: { run: async (_task, runtime) => { reached.resolve(); await aborted(runtime.signal); } },
    abort: async () => { aborts.push("vanishing:abort"); },
  });
  const registration = addTask(registry, Vanishing, "vanishing");
  const runningId = await opened.harness.root(context).then(root =>
    root.commit(tx => tx.createTask(Vanishing, null, { ownership: { kind: "conversation" } }), context));
  await reached.promise;
  registration.dispose();
  const runningMark = await opened.harness.abortTask(runningId, context);
  await opened.harness.waitForTask(runningId, context);
  const running = { mark: runningMark, task: await view(opened, runningId), aborts: [...aborts] };

  await opened.close();
  return { marks, atMark, settled, running };
}

/** Marked before close, never scheduled; the next process installs only one of the two definitions. */
async function marksAcrossReopen(path: string) {
  aborts.length = 0;
  const Removed = versioned("test.removed", 1, "removed");
  const Kept = versioned("test.kept", 1, "kept");
  const registry = createRegistry();
  addTask(registry, Removed, "removed");
  addTask(registry, Kept, "kept");
  let opened = await open(path, registry);
  const orphanId = await create(opened, Removed);
  const handlerId = await create(opened, Kept);
  await opened.harness.abortTask(orphanId, context);
  await opened.harness.abortTask(handlerId, context);
  await opened.close();
  const next = createRegistry();
  addTask(next, Kept, "kept");
  opened = await open(path, next);
  const reopened = { orphan: await view(opened, orphanId), handler: await view(opened, handlerId) };
  const idle = opened.harness.waitForIdle(context);
  opened.harness.resume();
  await idle;
  await opened.harness.waitForTask(handlerId, context);
  const settled = { orphan: await view(opened, orphanId), handler: await view(opened, handlerId),
    aborts: [...aborts], reports: reports(opened) };
  await opened.close();
  return { reopened, settled };
}

const scenarios: Record<string, (path: string) => Promise<unknown>> = {
  reinstallAcrossReopen, newerRecordWaits, failedMigrationAcrossProcesses, orphanOrAbort, marksAcrossReopen,
};
const observed: Record<string, unknown> = {};
const dir = await mkdtemp(join(tmpdir(), "definition-reinstall-"));
try {
  for (const [name, run] of Object.entries(scenarios)) observed[name] = await run(join(dir, `${name}.sqlite`));
} finally { await rm(dir, { recursive: true, force: true }); }

const result = observed as Record<string, any>;
assert.equal(result.reinstallAcrossReopen.reinstalled.task.state.status, "terminal");
assert.equal(result.failedMigrationAcrossProcesses.fixed.task.version, 2);
assert.deepEqual(result.orphanOrAbort.settled.blocked.state.outcome, { status: "orphaned", reason: "missing_task" });
assert.deepEqual(result.orphanOrAbort.settled.aborts, ["kept:abort"]);
assert.deepEqual(result.marksAcrossReopen.settled.aborts, ["kept:abort"]);
console.log(JSON.stringify(observed, null, 2));
