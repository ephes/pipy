// Port of Pi's harness-sleep, also sampling an early resume after clock rollback.
// MIT (c) 2025 Mario Zechner. See tests/fixtures/durable/UPSTREAM-LICENSE.txt.
import assert from "node:assert/strict";
import { writeFileSync } from "node:fs";
import { setImmediate as turn } from "node:timers/promises";
import { defineTask, MemoryStorage } from "@earendil-works/pi-durable";
import { context } from "./packages/durable/test/session-support.ts";
import { completed, openTasks } from "./packages/durable/test/task-support.ts";

async function until(check: () => Promise<boolean> | boolean) {
  for (let n = 0; n < 10000; n++) {
    if (await check()) return;
    await turn();
  }
  throw Error("Harness did not reach the observation point");
}

async function nap(fireAt: number) {
  let now = 1000;
  const resumed: number[] = [];
  const timers: { at: number; disarmed: boolean; fire: () => void }[] = [];
  const task = defineTask({
    name: "fixture.nap", version: 1, initial: () => ({phase: "start"}),
    phases: {
      start: async (_task, runtime, ctx) => {
        await runtime.sleepUntil(runtime.now() + 500, {phase: "after"}, ctx);
      },
      after: async (_task, runtime, ctx) => {
        resumed.push(runtime.now());
        await runtime.commit(() => completed(runtime.now()), ctx);
      },
    },
    abort: async () => { throw Error("unexpected abort"); },
  });
  const {harness, reports} = await openTasks(new MemoryStorage(), [task], {
    now: () => now,
    setTimer: (fire, delay, options) => {
      if (options.background) return;
      const timer = {at: now + delay, disarmed: false, fire};
      timers.push(timer);
      return () => { timer.disarmed = true; };
    },
  });
  try {
    const root = await harness.root(context);
    const id = await root.commit(tx => tx.createTask(task, null, {ownership: {kind: "conversation"}}), context);
    harness.resume();
    await until(() => timers.some(t => !t.disarmed && t.at === 1500));
    const samples = [];
    for (now of [1499, 1000]) {
      harness.resume();
      harness.resume();
      await turn();
      const state = (await harness.getTask(id, context))!.state;
      assert.equal(state.status, "sleeping");
      samples.push({now, until: state.until, calls: resumed.length});
    }
    now = fireAt;
    const live = timers.filter(t => !t.disarmed);
    assert.equal(live.length, 1);
    live[0].fire();
    // waitForTask would call resume() and mask a timer that failed to wake the task.
    await until(async () => (await harness.getTask(id, context))!.state.status === "terminal");
    assert.deepEqual(reports, []);
    return {armedAt: live[0].at, samples, resumed};
  } finally {
    await harness.close(context);
  }
}

async function staleInvocationTimer() {
  const calls: string[] = [];
  const timers: {fire: () => void; disarmed: boolean}[] = [];
  const task = defineTask({
    name: "fixture.timed", version: 1, initial: () => ({phase: "run"}),
    phases: {run: async (_task, runtime, ctx) => {
      runtime.setTimer(() => calls.push("late"), 60000);
      await runtime.commit(() => completed(null), ctx);
    }},
    abort: async () => { throw Error("unexpected abort"); },
  });
  const {harness, reports} = await openTasks(new MemoryStorage(), [task], {
    now: () => 1000,
    setTimer: (fire, delay, options) => {
      if (options.background) return;
      assert.equal(delay, 60000);
      const timer = {fire, disarmed: false};
      timers.push(timer);
      return () => { timer.disarmed = true; };
    },
  });
  try {
    const root = await harness.root(context);
    const id = await root.commit(tx => tx.createTask(task, null, {ownership: {kind: "conversation"}}), context);
    await harness.waitForTask(id, context);
    await until(() => timers.length === 1 && timers[0].disarmed);
    timers[0].fire();
    assert.deepEqual(reports, []);
    return {disarmed: timers[0].disarmed, calls};
  } finally {
    await harness.close(context);
  }
}

const trace = {due: await nap(1500), late: await nap(1550), stale: await staleInvocationTimer()};
writeFileSync(process.argv[2] + "/trace.json", JSON.stringify(trace, null, 2) + "\n");
