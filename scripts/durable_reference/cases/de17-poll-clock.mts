// Pi harness-restart-failure: a replacement clock behind an interrupted poll.
// MIT (c) 2025 Mario Zechner. See tests/fixtures/durable/UPSTREAM-LICENSE.txt.
import assert from "node:assert/strict";
import { writeFileSync } from "node:fs";
import { fauxAssistantMessage } from "@earendil-works/pi-ai";
import { Harness, LiveDoc } from "@earendil-works/pi-durable";
import { openNodeSqliteStorage } from "./packages/durable/src/storage/sqlite/node.ts";
import { chatSetup } from "./packages/durable/test/chat-support.ts";
import { context } from "./packages/durable/test/session-support.ts";
import { aborted, deferred } from "./packages/durable/test/task-support.ts";

const folder = process.argv[2];
const path = folder + "/session.sqlite";
const setup = chatSetup({deferred: {pollAfterMs: 10}});
setup.faux.setResponses([fauxAssistantMessage("deferred answer")]);
const polling = deferred();
const handles: string[] = [];
const models = new Proxy(setup.models, {
  get(target, key) {
    if (key === "fetchDeferred") return (_model, handle, options) => {
      handles.push(handle.id);
      polling.resolve();
      return aborted(options.signal);
    };
    const value = Reflect.get(target, key, target);
    return typeof value === "function" ? value.bind(target) : value;
  },
});
let now = 1000;
const sleeping = deferred<number>();
const options = {
  models, registry: setup.registry, now: () => now,
  settings: {retry: {enabled: false}, stream: {deferred: true}},
  onWake: wake => { if (!wake.active && wake.at !== undefined) sleeping.resolve(wake.at); },
};
const inner = await openNodeSqliteStorage(path);
let dead = false;
// Same crash cut as upstream: stop all subsequent storage calls, including clean close.
const storage = new Proxy(inner, {
  get(target, key) {
    const value = Reflect.get(target, key, target);
    if (typeof value !== "function") return value;
    return (...args) => dead ? new Promise(() => {}) : value.apply(target, args);
  },
});
try {
  const first = await Harness.open(storage, options, context);
  const root = await first.root(context, {agent: {model: {provider: "faux", modelId: "faux-1"}}});
  first.resume();
  const submission = await root.submit({type: "input", content: "hi"}, context);
  now = await sleeping.promise;
  assert.equal(now, 1010);
  first.resume();
  await polling.promise;
  const taskId = (await first.snapshot(LiveDoc, root.id, context)).run.taskId;
  const cut = (await first.getTask(taskId, context)).state;
  assert.equal(cut.status, "running");
  assert.equal(cut.checkpoint.phase, "poll");
  dead = true;
  now = 1000;
  const second = await Harness.open(await openNodeSqliteStorage(path), options, context);
  try {
    const restarts = (await second.getTask(taskId, context)).restarts;
    second.resume();
    const result = await (await second.submission(submission.id, context)).wait(context);
    const trace = {
      pollAt: cut.checkpoint.pollAt, reopenedAt: now, restarts,
      status: result.status, reason: result.reason,
      requests: setup.faux.state.callCount, polls: handles.length,
      cancelledOriginal: setup.faux.state.cancelledDeferred.some(handle => handle.id === handles[0]),
    };
    writeFileSync(folder + "/trace.json", JSON.stringify(trace, null, 2) + "\n");
  } finally {
    await second.close(context);
  }
} finally {
  await inner.close(context);
}
