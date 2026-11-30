// Pi harness-restart-failure, with explicit provider barriers and a manual clock.
// MIT (c) 2025 Mario Zechner. See tests/fixtures/durable/UPSTREAM-LICENSE.txt.
import assert from "node:assert/strict";
import { writeFileSync } from "node:fs";
import { fauxAssistantMessage } from "@earendil-works/pi-ai";
import { Harness, LiveDoc, type HarnessOptions } from "@earendil-works/pi-durable";
import { openNodeSqliteStorage } from "./packages/durable/src/storage/sqlite/node.ts";
import { chatSetup, unanswered } from "./packages/durable/test/chat-support.ts";
import { context } from "./packages/durable/test/session-support.ts";
import { aborted, deferred } from "./packages/durable/test/task-support.ts";

const [folder, program] = process.argv.slice(2);
type Scenario = "poll-clock" | "request-crash" | "poll-crash" | "clean-close" | "exhausted";

async function owner(path: string, options: HarnessOptions) {
  const inner = await openNodeSqliteStorage(path);
  let dead = false;
  // A cut prevents every later storage call, including the close that would
  // otherwise put this running task back to pending.
  const storage = new Proxy(inner, {
    get(target, key) {
      const value = Reflect.get(target, key, target);
      if (typeof value !== "function") return value;
      return (...args) => dead ? new Promise(() => {}) : value.apply(target, args);
    },
  });
  const harness = await Harness.open(storage, options, context);
  return {harness, cut() { dead = true; }, inner};
}

async function recovery(name: Scenario) {
  const path = folder + "/" + name + ".sqlite";
  const poll = name === "poll-clock" || name === "poll-crash";
  const clean = name === "clean-close";
  const retryEnabled = !clean && name !== "poll-clock";
  const cuts = name === "exhausted" ? 2 : 1;
  const setup = chatSetup({deferred: {pollAfterMs: 10}});
  const requests = Array.from({length: cuts}, () => unanswered());
  setup.faux.setResponses([
    ...(poll ? [] : requests.map(request => request.step)),
    fauxAssistantMessage("answer"),
  ]);
  const polling = deferred();
  const handles: string[] = [];
  const models = new Proxy(setup.models, {
    get(target, key) {
      if (key === "fetchDeferred") return (model, handle, options) => {
        handles.push(handle.id);
        if (handles.length > 1) return target.fetchDeferred(model, handle, options);
        polling.resolve();
        return aborted(options.signal);
      };
      const value = Reflect.get(target, key, target);
      return typeof value === "function" ? value.bind(target) : value;
    },
  });
  let now = 1000;
  let sleeping = deferred<number>();
  const options = {
    models, registry: setup.registry, now: () => now,
    settings: {retry: {enabled: retryEnabled, maxRetries: 1, baseDelayMs: 100}, stream: {deferred: poll}},
    onWake: wake => { if (!wake.active && wake.at !== undefined) sleeping.resolve(wake.at); },
  };
  const abandoned = [];
  const opens = [];
  let host = await owner(path, options);
  try {
    const root = await host.harness.root(context, {agent: {model: {provider: "faux", modelId: "faux-1"}}});
    const cid = root.id;
    host.harness.resume();
    const submission = await root.submit({type: "input", content: "hi"}, context);
    if (poll) {
      now = await sleeping.promise;
      assert.equal(now, 1010);
      host.harness.resume();
    }
    for (let index = 0; index < cuts; index++) {
      await (poll ? polling.promise : requests[index].reached);
      const taskId = (await host.harness.snapshot(LiveDoc, cid, context)).run.taskId;
      const cut = (await host.harness.getTask(taskId, context)).state;
      assert.equal(cut.status, "running");
      assert.equal(cut.checkpoint.phase, poll ? "poll" : "request");
      if (clean) {
        await host.harness.close(context);
      } else {
        host.cut();
        abandoned.push(host.inner);
      }
      if (poll) now = 1000;
      sleeping = deferred<number>();
      host = await owner(path, options);
      const reopened = await host.harness.getTask(taskId, context);
      const observation = {
        phase: cut.checkpoint.phase, attempt: cut.checkpoint.attempt,
        ...(poll ? {pollAt: cut.checkpoint.pollAt} : {}),
        now, restarts: reopened.restarts ?? null,
      };
      host.harness.resume();
      if (retryEnabled && index === 0) {
        const at = await sleeping.promise;
        const record = await host.harness.getTask(taskId, context);
        const live = await host.harness.snapshot(LiveDoc, cid, context);
        assert.equal(record.state.status, "sleeping");
        const cp = record.state.checkpoint;
        assert.equal(cp.phase, "retry");
        Object.assign(observation, {retry: {
          at, storedUntil: record.state.until, checkpointUntil: cp.until, liveAt: live.generation.retry.at,
          liveAttempt: live.generation.attempt, checkpointAttempt: cp.attempt,
          next: cp.poll === undefined ? "request" : "poll",
          requestsBeforeDue: setup.faux.state.callCount, pollsBeforeDue: handles.length,
          ...(poll ? {keptHandle: cp.poll.handle.id === handles[0]} : {}),
        }});
        now = at;
        host.harness.resume();
      }
      opens.push(observation);
    }
    const result = await (await host.harness.submission(submission.id, context)).wait(context);
    const cancelled = setup.faux.state.cancelledDeferred;
    return {
      opens, status: result.status, ...(result.reason === undefined ? {} : {reason: result.reason}),
      requests: setup.faux.state.callCount, polls: handles.length,
      samePollHandle: handles.length > 1 && handles.every(handle => handle === handles[0]),
      cancelledOriginal: cancelled.some(handle => handle.id === handles[0]),
    };
  } finally {
    // An abandoned owner cannot close. Release its SQLite connection directly.
    if (!abandoned.includes(host.inner)) await host.harness.close(context);
    for (const inner of abandoned) await inner.close(context);
  }
}

let trace;
if (program === "poll-clock") {
  const result = await recovery("poll-clock");
  const [row] = result.opens;
  trace = {
    pollAt: row.pollAt, reopenedAt: row.now, restarts: row.restarts,
    status: result.status, reason: result.reason, requests: result.requests,
    polls: result.polls, cancelledOriginal: result.cancelledOriginal,
  };
} else {
  trace = {};
  for (const name of ["request-crash", "poll-crash", "clean-close", "exhausted"] as const) {
    trace[name] = await recovery(name);
  }
}
writeFileSync(folder + "/trace.json", JSON.stringify(trace, null, 2) + "\n");
