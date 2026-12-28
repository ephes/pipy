// Run from the Pi 1.12.0 snapshot root. Pi-derived MIT (c) 2025 Mario Zechner.
// See tests/fixtures/durable/UPSTREAM-LICENSE.txt.
// The `migration_failed` host report (scheduler.ts `#resolve`) on Node SQLite:
// its shape (task, extension, the error), its place among the commits a
// commit observer sees, once per task and definition (a throwing migrate, a
// newer definition without one), again for a new definition or process, from
// a reservation and from an abort that orphans the task.
import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import type { JsonValue } from "@earendil-works/chord";
import { createRegistry, defineTask, type Registry, type TaskId } from "@earendil-works/pi-durable";
import { openNodeSqliteStorage } from "./packages/durable/src/storage/sqlite/node.ts";
import { addTask } from "./packages/durable/test/harness-support.ts";
import { context, flush } from "./packages/durable/test/session-support.ts";
import { completed, eventually, openTasks } from "./packages/durable/test/task-support.ts";

type Step = { phase: "run" };
type Migrate = (input: JsonValue, checkpoint: JsonValue, fromVersion: number) => { input: null; checkpoint: Step };

function versioned(name: string, version: number, migrate?: Migrate) {
  return defineTask<null, Step, string>({
    name, version, initial: () => ({ phase: "run" }),
    phases: { run: (_task, runtime, ctx) => runtime.commit(() => completed(`${name}@${version}`), ctx) },
    ...(migrate === undefined ? {} : { migrate }),
  });
}

/** Task labels per store, so IDs never reach the fixture. */
const labels = new Map<string, string>();
// The creation commit publishes before createTask returns: the next new ID takes the pending label.
let next: string | undefined;
const label = (id: TaskId | string) => {
  if (!labels.has(String(id)) && next !== undefined) { labels.set(String(id), next); next = undefined; }
  return labels.get(String(id)) ?? "?";
};

async function open(path: string, registry: Registry = createRegistry()) {
  const opened = await openTasks(await openNodeSqliteStorage(path), [], { registry });
  const log: string[] = [];
  opened.harness.observeCommits({
    advance: (publication) => {
      for (const change of publication.changes) {
        if (change.type !== "task") continue;
        const record = change.value;
        const state = record.state.status === "terminal" ? `terminal:${record.state.outcome.status}` : record.state.status;
        log.push(`commit ${label(record.id)} ${state}`);
      }
    },
    end: () => {},
  });
  const shapes: object[] = [];
  // onReport pushes the error, then the info: wrap the info push so the log
  // keeps the order of reports among the commits the observer sees.
  const push = opened.infos.push.bind(opened.infos);
  opened.infos.push = (...items) => {
    for (const info of items) {
      const error = opened.reports[opened.reports.length - 1] as Error;
      const task = "task" in info && info.task !== undefined ? info.task : undefined;
      log.push(`report ${info.kind}${task === undefined ? "" : ` ${label(task.id)}`}`);
      shapes.push({
        kind: info.kind,
        task: task === undefined ? null : { id: label(task.id), kind: task.kind, conversation: "root" },
        extension: "extension" in info ? info.extension ?? null : null,
        reason: "reason" in info ? info.reason : null,
        message: error instanceof Error ? error.message : String(error),
        thrown: thrown.has(error),
      });
    }
    return push(...items);
  };
  const close = async () => { await opened.harness.close(context); };
  return { ...opened, log, shapes, close };
}

type Opened = Awaited<ReturnType<typeof open>>;
const thrown = new Set<unknown>();

function failing(name: string, counter: { n: number }) {
  return versioned(name, 2, () => {
    counter.n++;
    const error = new Error(`cannot migrate ${name}`);
    thrown.add(error);
    throw error;
  });
}

async function create(opened: Opened, name: string, version: number, as: string) {
  const root = await opened.harness.root(context);
  next = as;
  const id = await root.commit(tx => tx.createTask(versioned(name, version), null, { ownership: { kind: "conversation" } }), context);
  assert.equal(label(id), as);
  return id;
}

async function state(opened: Opened, id: TaskId) {
  const stored = (await opened.harness.getTask(id, context))!;
  const status = stored.state.status === "terminal" ? `terminal:${stored.state.outcome.status}` : stored.state.status;
  return { version: stored.version, status };
}

/**
 * One reservation pass: a failing migration (a) beside a runnable task (b). The report goes out before the commit
 * that reserves b; a later pass and an unrelated install do not report again; a reopened process reports again.
 */
async function reservation(path: string) {
  labels.clear();
  let opened = await open(path);
  const a = await create(opened, "test.a", 1, "a");
  const b = await create(opened, "test.b", 1, "b");
  await opened.close();

  const counter = { n: 0 };
  const failingA = failing("test.a", counter);
  let registry = createRegistry();
  addTask(registry, failingA, "jobs");
  addTask(registry, versioned("test.b", 1), "other");
  opened = await open(path, registry);
  opened.harness.resume();
  await opened.harness.waitForTask(b, context);
  await eventually(() => counter.n === 1);
  addTask(registry, versioned("test.unrelated", 1), "unrelated");
  await flush();
  const c = await create(opened, "test.b", 1, "c");
  await opened.harness.waitForTask(c, context);
  await flush();
  const first = { log: opened.log, reports: opened.shapes, migrations: counter.n, a: await state(opened, a) };
  await opened.close();

  registry = createRegistry();
  addTask(registry, failingA, "jobs");
  opened = await open(path, registry);
  opened.harness.resume();
  await eventually(() => counter.n === 2);
  await flush();
  const reopened = { log: opened.log, reports: opened.shapes, migrations: counter.n, a: await state(opened, a) };
  await opened.close();
  return { first, reopened };
}

/** A newer definition without `migrate`: reported once; a new Task object without one is reported again. */
async function missingMigrate(path: string) {
  labels.clear();
  let opened = await open(path);
  const d = await create(opened, "test.d", 1, "d");
  await opened.close();

  const registry = createRegistry();
  const installed = addTask(registry, versioned("test.d", 2), "jobs");
  opened = await open(path, registry);
  opened.harness.resume();
  await eventually(() => opened.shapes.length === 1);
  addTask(registry, versioned("test.unrelated", 1), "unrelated");
  await flush();
  const once = { log: [...opened.log], reports: [...opened.shapes] };
  installed.dispose();
  addTask(registry, versioned("test.d", 2), "jobs2");
  await eventually(() => opened.shapes.length === 2);
  await flush();
  const replaced = { log: opened.log, reports: opened.shapes, d: await state(opened, d) };
  await opened.close();
  return { once, replaced };
}

/** An abort of a task whose migration fails: reported, then orphaned in the mark commit; scheduling never ran. */
async function abortOrphans(path: string) {
  labels.clear();
  let opened = await open(path);
  const e = await create(opened, "test.e", 1, "e");
  await opened.close();

  const counter = { n: 0 };
  const registry = createRegistry();
  addTask(registry, failing("test.e", counter), "jobs");
  opened = await open(path, registry);
  const mark = await opened.harness.abortTask(e, context);
  await flush();
  const result = { mark, log: opened.log, reports: opened.shapes, migrations: counter.n, e: await state(opened, e) };
  await opened.close();
  return result;
}

const directory = await mkdtemp(join(tmpdir(), "pi-migration-failed-"));
try {
  const result = {
    reservation: await reservation(join(directory, "reservation.sqlite")),
    missingMigrate: await missingMigrate(join(directory, "missing.sqlite")),
    abortOrphans: await abortOrphans(join(directory, "abort.sqlite")),
  };
  assert.equal(result.reservation.first.migrations, 1);
  process.stdout.write(`${JSON.stringify(result, null, 2)}\n`);
} finally {
  await rm(directory, { recursive: true, force: true });
}
