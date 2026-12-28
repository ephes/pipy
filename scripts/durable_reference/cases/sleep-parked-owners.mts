// Run from the Pi 1.12.0 snapshot root. Pi-derived MIT (c) 2025 Mario Zechner.
// See tests/fixtures/durable/UPSTREAM-LICENSE.txt.
// harness-sleep wake activity over parked owners, a sleeper's abort and a task
// without a definition, each across Node SQLite close and reopen.
import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { defineTask, type TaskId, type Wake } from "@earendil-works/pi-durable";
import { openNodeSqliteStorage } from "./packages/durable/src/storage/sqlite/node.ts";
import { context, flush } from "./packages/durable/test/session-support.ts";
import { abortedWith, completed, eventually, openTasks } from "./packages/durable/test/task-support.ts";

type NapState = { phase: "start" } | { phase: "after"; slept: number };
const calls: string[] = [];
const children: TaskId[] = [];

function napTask(delay: number) {
  return defineTask<null, NapState, number>({
    name: "test.nap", version: 1, initial: () => ({ phase: "start" }),
    phases: {
      start: async (_task, runtime, ctx) => {
        await runtime.sleepUntil(runtime.now() + delay, { phase: "after", slept: delay }, ctx);
      },
      after: async (_task, runtime, ctx) => {
        calls.push(`after@${runtime.now()}`);
        const resumed = runtime.now();
        await runtime.commit(() => completed(resumed), ctx);
      },
    },
    abort: async (_task, runtime, ctx) => {
      calls.push(`abort@${runtime.now()}`);
      await runtime.commit(() => abortedWith("test"), ctx);
    },
  });
}

const Child = napTask(500);
type ParentState = { phase: "start" } | { phase: "joined"; child: TaskId<number> };
const Parent = defineTask<{ hold: boolean }, ParentState, null>({
  name: "test.parent", version: 1, initial: () => ({ phase: "start" }),
  phases: {
    start: async (task, runtime, ctx) => {
      await runtime.commit(async tx => {
        const child = await tx.createTask(Child, null, { ownership: { kind: "task", taskId: task.id } });
        children.push(child);
        return task.input.hold
          ? { status: "running", checkpoint: { phase: "joined", child } }
          : { status: "waiting", checkpoint: { phase: "joined", child }, on: [child], policy: "allSettled" };
      }, ctx);
    },
    joined: async (_task, runtime, ctx) => {
      calls.push(`joined@${runtime.now()}`);
      await runtime.commit(() => completed(null), ctx);
    },
  },
  abort: async () => { throw Error("unexpected parent abort"); },
});

async function open(path: string, now: number, tasks = [Parent, Child]) {
  const wakes: Wake[] = [];
  const opened = await openTasks(await openNodeSqliteStorage(path), tasks, {
    now: () => now, onWake: wake => { wakes.push(wake); },
  });
  return { ...opened, wakes };
}

/** A stored state with the child's task ID replaced by "child", since task IDs are store sequences. */
async function state(harness: Awaited<ReturnType<typeof open>>["harness"], id: TaskId) {
  const child = children.at(-1);
  const name = (task: unknown) => task === child ? "child" : task;
  const stored = structuredClone((await harness.getTask(id, context))!.state) as Record<string, any>;
  if (stored.checkpoint?.child !== undefined) stored.checkpoint.child = name(stored.checkpoint.child);
  if (Array.isArray(stored.on)) stored.on = stored.on.map(name);
  return stored;
}

/** harness-sleep's settle(): let microtasks and a few timer turns run a scheduling pass. */
async function settle(): Promise<void> {
  await flush();
  await new Promise(resolve => setTimeout(resolve, 20));
  await flush();
}

async function idleWake(harness: Awaited<ReturnType<typeof open>>["harness"], at?: number) {
  await eventually(() => !harness.wake().active && harness.wake().at === at);
  return harness.wake();
}

async function parked(path: string, hold: boolean) {
  calls.length = 0;
  children.length = 0;
  const parkedAs = hold ? "completing" : "waiting";
  let host = await open(path, 1000);
  const root = await host.harness.root(context);
  const id = await root.commit(tx => tx.createTask(Parent, { hold }, { ownership: { kind: "conversation" } }), context);
  host.harness.resume();
  await eventually(async () => (await state(host.harness, id)).status === parkedAs);
  const child = children.at(-1)!;
  assert.equal(children.length, 1);
  await eventually(async () => (await state(host.harness, child)).status === "sleeping");
  const live = { parent: await state(host.harness, id), child: await state(host.harness, child),
    wake: await idleWake(host.harness, 1500), calls: [...calls] };
  await host.harness.close(context);

  host = await open(path, 1200);
  const early = { parent: await state(host.harness, id), child: await state(host.harness, child),
    wake: await idleWake(host.harness, 1500) };
  host.harness.resume();
  await settle();
  const resumedEarly = { wake: await idleWake(host.harness, 1500), calls: [...calls] };
  await host.harness.close(context);

  host = await open(path, 1500);
  const due = { wake: host.harness.wake() };
  host.harness.resume();
  await host.harness.waitForTask(id, context);
  const done = { parent: await state(host.harness, id), child: await state(host.harness, child),
    wake: await idleWake(host.harness), calls: [...calls] };
  assert.deepEqual(host.reports, []);
  await host.harness.close(context);
  return { live, early, resumedEarly, due, done };
}

async function abortSleeper(path: string) {
  calls.length = 0;
  const Nap = napTask(60_000);
  let host = await open(path, 1000, [Nap]);
  const root = await host.harness.root(context);
  const id = await root.commit(tx => tx.createTask(Nap, null, { ownership: { kind: "conversation" } }), context);
  host.harness.resume();
  await eventually(async () => (await state(host.harness, id)).status === "sleeping");
  await host.harness.close(context);

  host = await open(path, 1000, [Nap]);
  const reopened = { state: await state(host.harness, id), wake: await idleWake(host.harness, 61_000) };
  host.harness.resume();
  await host.harness.abortTask(id, context);
  const ended = (await host.harness.waitForTask(id, context)).state;
  const after = { state: ended, wake: await idleWake(host.harness), calls: [...calls] };
  await host.harness.close(context);

  host = await open(path, 61_000, [Nap]);
  host.harness.resume();
  await settle();
  const cold = { state: await state(host.harness, id), wake: await idleWake(host.harness), calls: [...calls] };
  assert.deepEqual(host.reports, []);
  await host.harness.close(context);
  return { reopened, after, cold };
}

async function missingDefinition(path: string) {
  const Missing = napTask(10);
  let host = await open(path, 1000, []);
  const root = await host.harness.root(context);
  const id = await root.commit(tx => tx.createTask(Missing, null, { ownership: { kind: "conversation" } }), context);
  const created = await idleWake(host.harness);
  host.harness.resume();
  await settle();
  const resumed = await idleWake(host.harness);
  await host.harness.close(context);
  host = await open(path, 1000, []);
  const reopened = { state: await state(host.harness, id), wake: await idleWake(host.harness) };
  host.harness.resume();
  await settle();
  const resumedAgain = await idleWake(host.harness);
  await host.harness.close(context);
  return { created, resumed, reopened, resumedAgain };
}

const dir = await mkdtemp(join(tmpdir(), "sleep-parked-"));
try {
  const trace = {
    waiting: await parked(join(dir, "waiting.sqlite"), false),
    held: await parked(join(dir, "held.sqlite"), true),
    abortSleeper: await abortSleeper(join(dir, "abort.sqlite")),
    missingDefinition: await missingDefinition(join(dir, "missing.sqlite")),
  };
  console.log(JSON.stringify(trace, null, 2));
} finally { await rm(dir, { recursive: true, force: true }); }
