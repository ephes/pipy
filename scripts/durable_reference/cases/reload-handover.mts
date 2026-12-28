// Run from the Pi 1.12.0 snapshot root. Pi-derived MIT (c) 2025 Mario Zechner.
// See tests/fixtures/durable/UPSTREAM-LICENSE.txt.
// harness-tasks-recovery "definition handover" on Node SQLite: a registry
// reload while phase a runs, the run's outcome and reports, a failed handover
// migration repaired after reopen, and a session document whose token is
// reinstalled with a newer version, each stage on a reopened store.
import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import type { Context, JsonValue } from "@earendil-works/chord";
import { createRegistry, defineDoc, defineTask, type TaskId, type TaskRuntime } from "@earendil-works/pi-durable";
import { SessionImpl } from "./packages/durable/src/session/session.ts";
import { openNodeSqliteStorage } from "./packages/durable/src/storage/sqlite/node.ts";
import { addTask } from "./packages/durable/test/harness-support.ts";
import { context, flush } from "./packages/durable/test/session-support.ts";
import { abortedWith, completed, deferred, eventually, openTasks } from "./packages/durable/test/task-support.ts";

type Handover = { phase: "a" } | { phase: "b" } | { phase: "c" };
type Gates = { readonly a?: Promise<void>; readonly b?: Promise<void> };
type Migrate = (input: JsonValue, checkpoint: JsonValue, fromVersion: number) => { input: null; checkpoint: Handover };

function handoverTask(label: string, version: number, log: string[], options: { gates?: Gates; migrate?: Migrate } = {}) {
  const advance = (phase: "a" | "b", next: Handover) =>
    async (_task: unknown, runtime: TaskRuntime<null, Handover, null, object>, ctx: Context) => {
      log.push(`${label}:${phase} start`);
      await options.gates?.[phase];
      await runtime.commit(() => ({ status: "running", checkpoint: next }), ctx);
      await flush();
      log.push(`${label}:${phase} end`);
    };
  return defineTask<null, Handover, null>({
    name: "test.handover", version, initial: () => ({ phase: "a" }),
    phases: {
      a: advance("a", { phase: "b" }),
      b: advance("b", { phase: "c" }),
      c: async (_task, runtime, ctx) => {
        log.push(`${label}:c`);
        await runtime.commit(() => completed(label), ctx);
      },
    },
    abort: async (_task, runtime, ctx) => {
      log.push(`${label}:abort`);
      await runtime.commit(() => abortedWith(label), ctx);
    },
    ...(options.migrate === undefined ? {} : { migrate: options.migrate }),
  });
}

type Opened = Awaited<ReturnType<typeof openTasks>>;

async function record(opened: Opened, id: TaskId) {
  const stored = (await opened.harness.getTask(id, context))!;
  return { version: stored.version, state: stored.state, restarts: stored.restarts ?? null };
}

const infos = (opened: Opened) => opened.infos.map(info => ({
  kind: info.kind,
  reason: (info as { reason?: string }).reason ?? null,
  extension: (info as { extension?: string }).extension ?? null,
}));

/** Start test.handover v`version` as extension "jobs" and wait until phase a has started. */
async function start(path: string, log: string[], gates: Gates, version = 1) {
  const registry = createRegistry();
  const old = addTask(registry, handoverTask("old", version, log, { gates }), "jobs");
  const opened = await openTasks(await openNodeSqliteStorage(path), [], { registry });
  const root = await opened.harness.root(context);
  const id = await root.commit(tx => tx.createTask(handoverTask("old", version, log), null,
    { ownership: { kind: "conversation" } }), context);
  opened.harness.resume();
  await eventually(() => log.length === 1);
  return { opened, registry, old, id };
}

async function finish(opened: Opened, id: TaskId, log: string[]) {
  await opened.harness.waitForTask(id, context);
  const result = { log: [...log], record: await record(opened, id), reports: infos(opened) };
  await opened.harness.close(context);
  return result;
}

async function sameVersion(path: string) {
  const log: string[] = [];
  const gate = deferred();
  const { opened, registry, id } = await start(path, log, { a: gate.promise });
  addTask(registry, handoverTask("new", 1, log), "jobs");
  gate.resolve();
  return finish(opened, id, log);
}

async function newerWithMigration(path: string) {
  const log: string[] = [];
  const migrations: unknown[] = [];
  const gate = deferred();
  const { opened, registry, id } = await start(path, log, { a: gate.promise });
  addTask(registry, handoverTask("v2", 2, log, {
    migrate: (input, checkpoint, fromVersion) => {
      migrations.push({ input, checkpoint, fromVersion });
      return { input: null, checkpoint: { phase: "c" } };
    },
  }), "jobs");
  gate.resolve();
  return { ...(await finish(opened, id, log)), migrations };
}

async function keptOld(path: string) {
  const log: string[] = [];
  const gateA = deferred();
  const gateB = deferred();
  const { opened, registry, old, id } = await start(path, log, { a: gateA.promise, b: gateB.promise });
  old.dispose();
  gateA.resolve();
  await eventually(() => log.includes("old:b start"));
  addTask(registry, handoverTask("unmigratable", 2, log), "jobs");
  gateB.resolve();
  return finish(opened, id, log);
}

async function tooOld(path: string) {
  const log: string[] = [];
  const gate = deferred();
  const { opened, registry, id } = await start(path, log, { a: gate.promise }, 2);
  addTask(registry, handoverTask("older", 1, log), "jobs");
  gate.resolve();
  return finish(opened, id, log);
}

async function brokenThenReopened(path: string) {
  const log: string[] = [];
  const gate = deferred();
  let failures = 0;
  const { opened, registry, id } = await start(path, log, { a: gate.promise });
  addTask(registry, handoverTask("broken", 2, log, {
    migrate: () => { failures++; throw new Error("broken migration"); },
  }), "jobs");
  gate.resolve();
  await eventually(() => opened.infos.length === 1);
  await flush();
  const blocked = { log: [...log], record: await record(opened, id), reports: infos(opened), failures };
  await opened.harness.close(context);

  const migrations: unknown[] = [];
  const fixed = createRegistry();
  addTask(fixed, handoverTask("fixed", 2, log, {
    migrate: (input, checkpoint, fromVersion) => {
      migrations.push({ input, checkpoint, fromVersion });
      return { input: null, checkpoint: checkpoint as Handover };
    },
  }), "jobs");
  const reopened = await openTasks(await openNodeSqliteStorage(path), [], { registry: fixed });
  const beforeResume = await record(reopened, id);
  reopened.harness.resume();
  const done = await finish(reopened, id, log);
  return { blocked, beforeResume, done, migrations, failures };
}

async function memoAcrossHandover(path: string) {
  type Memoed = { phase: "a" } | { phase: "b" };
  const log: string[] = [];
  const gate = deferred();
  const reached = deferred();
  const memoTask = (label: string) => defineTask<null, Memoed, string>({
    name: "test.handover-memo", version: 1, initial: () => ({ phase: "a" }),
    phases: {
      a: async (_task, runtime, ctx) => {
        await runtime.memo("picked", label, ctx);
        reached.resolve();
        await gate.promise;
        await runtime.commit(() => ({ status: "running", checkpoint: { phase: "b" } }), ctx);
      },
      b: async (_task, runtime, ctx) => {
        const picked = await runtime.memo("picked", label, ctx);
        log.push(`${label}:b ${picked}`);
        await runtime.commit(() => completed(picked), ctx);
      },
    },
    abort: async () => {},
  });
  const registry = createRegistry();
  addTask(registry, memoTask("old"), "memo");
  const opened = await openTasks(await openNodeSqliteStorage(path), [], { registry });
  const root = await opened.harness.root(context);
  const id = await root.commit(tx => tx.createTask(memoTask("old"), null, { ownership: { kind: "conversation" } }), context);
  opened.harness.resume();
  await reached.promise;
  addTask(registry, memoTask("new"), "memo");
  gate.resolve();
  return finish(opened, id, log);
}

/** A session document whose token is reinstalled with a newer version, each step on a reopened file. */
async function documentReload(path: string) {
  const V1 = defineDoc<{ count: number }>({
    kind: "reload.counter", version: 1, scope: "session", initial: () => ({ count: 4 }), checkpointWhen: () => false,
  });
  const calls: unknown[] = [];
  const V3 = defineDoc<{ count: number; labels: string[] }>({
    kind: "reload.counter", version: 3, scope: "session", initial: () => ({ count: 0, labels: [] }),
    checkpointWhen: () => false,
    migrate: (value, fromVersion) => {
      calls.push({ value: structuredClone(value), fromVersion });
      return { count: (value.count as number) + 10, labels: ["migrated"] };
    },
  });
  const stages: Record<string, unknown> = {};
  const step = async <T>(name: string, run: (session: SessionImpl) => Promise<T>) => {
    const session = new SessionImpl(await openNodeSqliteStorage(path));
    try { stages[name] = await run(session); } finally { await session.close(context); }
  };
  const refusal = (promise: Promise<unknown>) => promise.then(() => null, (error: Error) => error.message);
  await step("stored", async session => {
    await session.commit(async tx => { (await tx.doc(V1)).count = 4; }, context);
    return await session.snapshot(V1, context);
  });
  await step("migratedRead", async session => ({
    v3: await session.snapshot(V3, context),
    calls: [...calls],
  }));
  await step("olderAfterRead", async session => ({ v1: await session.snapshot(V1, context) }));
  await step("firstWrite", async session => {
    await session.commit(tx => tx.doc(V3).then(() => undefined), context);
    return { v3: await session.snapshot(V3, context), calls: calls.length };
  });
  await step("afterBase", async session => ({
    v3: await session.snapshot(V3, context),
    calls: calls.length,
    v1Refused: await refusal(session.snapshot(V1, context)),
  }));
  return stages;
}

const scenarios: Record<string, (path: string) => Promise<unknown>> = {
  sameVersion, newerWithMigration, keptOld, tooOld, brokenThenReopened, memoAcrossHandover, documentReload,
};

const observed: Record<string, unknown> = {};
const dir = await mkdtemp(join(tmpdir(), "reload-handover-"));
try {
  for (const [name, run] of Object.entries(scenarios)) observed[name] = await run(join(dir, `${name}.sqlite`));
} finally { await rm(dir, { recursive: true, force: true }); }

const result = observed as Record<string, any>;
assert.deepEqual(result.sameVersion.log, ["old:a start", "old:a end", "new:b start", "new:b end", "new:c"]);
assert.deepEqual(result.newerWithMigration.log, ["old:a start", "old:a end", "v2:c"]);
assert.equal(result.newerWithMigration.record.version, 2);
assert.deepEqual(result.keptOld.reports.map((r: any) => r.reason), ["missing_task", "migration_failed"]);
assert.deepEqual(result.tooOld.reports.map((r: any) => r.reason), ["task_too_old"]);
assert.equal(result.brokenThenReopened.blocked.record.state.status, "pending");
assert.equal(result.brokenThenReopened.done.record.version, 2);
assert.deepEqual(result.memoAcrossHandover.log, ["new:b old"]);
assert.deepEqual(result.documentReload.migratedRead.v3, { count: 14, labels: ["migrated"] });
console.log(JSON.stringify(observed, null, 2));
