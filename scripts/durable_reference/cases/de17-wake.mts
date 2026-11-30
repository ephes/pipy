// Pi harness-sleep wake semantics over committed synthetic ordinary leaf tasks.
// MIT (c) 2025 Mario Zechner. See tests/fixtures/durable/UPSTREAM-LICENSE.txt.
import assert from "node:assert/strict";
import { writeFileSync } from "node:fs";
import { setImmediate as turn } from "node:timers/promises";
import { defineTask } from "@earendil-works/pi-durable";
import { context, ControlledStorage, followCommits } from "./packages/durable/test/session-support.ts";
import { openTasks } from "./packages/durable/test/task-support.ts";

const storage = new ControlledStorage();
const neverRun = async () => { throw Error("scheduling must stay paused"); };
const task = defineTask({
  name: "fixture.nap", version: 1, initial: () => ({phase: "after", slept: 1000}),
  phases: {after: neverRun}, abort: neverRun,
});
const events = [];
let adopted = "open";
const {harness, reports} = await openTasks(storage, [task], {
  now: () => 1000,
  onWake: wake => events.push({adopted, inReceipt: storage.adopting, wake}),
});
try {
  const root = await harness.root(context);
  await turn();
  let transition = "create";
  const stop = followCommits(harness, publication => {
    if (publication.changes.some(change => change.type === "task")) adopted = transition;
  });
  const ids = await root.commit(async tx => [
    await tx.createTask(task, null, {ownership: {kind: "conversation"}}),
    await tx.createTask(task, null, {ownership: {kind: "conversation"}}),
  ], context);
  await turn();
  const sleep = until => ({status: "sleeping", until, checkpoint: {phase: "after", slept: 1000}});
  const done = {status: "terminal", outcome: {status: "completed", result: null}};
  const snapshots = [];
  for (const [name, states] of [
    ["asleep", [sleep(3000), sleep(2000)]],
    ["mixed", [sleep(3000), sleep(1000)]],
    ["same-wake", [sleep(3000), sleep(999)]],
    ["one-left", [sleep(3000), done]],
    ["idle", [done, done]],
  ]) {
    transition = name;
    await harness.commit(async tx => {
      const rows = await Promise.all(ids.map(id => tx.task(id)));
      rows.forEach((row, i) => {
        if (row.state.status !== "terminal") tx.setTask({...row, state: states[i]});
      });
    }, context);
    await turn();
    const stored = await Promise.all(ids.map(async id => (await harness.getTask(id, context)).state));
    snapshots.push({name, states: stored, wake: harness.wake()});
  }
  stop();
  assert.deepEqual(reports, []);
  writeFileSync(process.argv[2] + "/trace.json", JSON.stringify({events, snapshots}, null, 2) + "\n");
} finally {
  await harness.close(context);
}
