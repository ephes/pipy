// Run from the Pi 1.12.0 snapshot root. Pi-derived MIT (c) 2025 Mario Zechner.
// See tests/fixtures/durable/UPSTREAM-LICENSE.txt.
import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { defineTask } from "@earendil-works/pi-durable";
import { openNodeSqliteStorage } from "./packages/durable/src/storage/sqlite/node.ts";
import { context } from "./packages/durable/test/session-support.ts";
import { completed, eventually, openTasks } from "./packages/durable/test/task-support.ts";

const work = defineTask<null, { phase: "finish" }, null>({
  name: "test.finish", version: 1, initial: () => ({ phase: "finish" }),
  phases: { finish: async (_task, runtime, ctx) => {
    await runtime.commit(() => completed(null), ctx);
  } },
  abort: async () => { throw Error("unexpected abort"); },
});

async function observe(path: string) {
  const open = async () => (await openTasks(await openNodeSqliteStorage(path), [work])).harness;
  const first = await open();
  async function completeFamily() {
    const root = await first.root(context);
    const [owner, member, child] = await first.commit(async tx => {
      const owner = await tx.createTask(work, null, { ownership: { kind: "conversation" }, conversationId: root.id });
      const ownership = { kind: "task", taskId: owner } as const;
      const member = await tx.createTask(work, null, { ownership });
      const child = await tx.createConversation({ ownership });
      return [owner, member, child.id] as const;
    }, context);
    const watch = await first.watchTaskGraph(context);
    try {
      const nodes = watch.value.tasks;
      assert.deepEqual(Object.keys(nodes).map(Number).sort((a, b) => a - b), [owner, member]);
      assert.deepEqual(nodes[owner].conversations, [child]);
      assert.deepEqual(nodes[member].conversations, []);
      const pending = [owner, member].map(id => ({
        status: nodes[id].state.status,
        inRoot: nodes[id].conversationId === root.id,
        owner: nodes[id].owner === undefined ? null : nodes[id].owner === owner ? "owner" : "other",
      }));
      watch.start(async () => {});
      first.resume();
      const outcomes = await Promise.all([owner, member].map(id => first.waitForTask(id, context)));
      await eventually(() => Object.keys(watch.value.tasks).length === 0);
      assert.deepEqual(outcomes.map(task => task.state.outcome.status), ["completed", "completed"]);
      return { root: root.id, owner, child, pending, outcomes: outcomes.map(task => task.state.outcome.status),
        after: Object.keys(watch.value.tasks) };
    } finally { await watch.stop(); }
  }
  const family = await completeFamily().finally(() => first.close(context));
  const second = await open();
  const entry = await (async () => {
    const watch = await second.watchTaskGraph(context);
    try { assert.deepEqual(watch.value.tasks, {}); } finally { await watch.stop(); }
    const child = await second.conversation(family.child, context);
    assert.ok(child);
    return child.commit(tx => tx.appendEntry(child.id, { kind: "after-owner", data: { n: 17 } }), context);
  })().finally(() => second.close(context));
  const storage = await openNodeSqliteStorage(path);
  try {
    const child = await storage.conversation(family.child, context);
    assert.deepEqual(child?.owner, { conversationId: family.root, taskId: family.owner });
    const inChild = await storage.entry(family.child, entry.id, context);
    assert.ok(inChild);
    return { pending: family.pending, outcomes: family.outcomes, after: family.after,
      entry: { kind: inChild.entry.kind, data: inChild.entry.data },
      visibleInRoot: (await storage.entry(family.root, entry.id, context)) !== undefined };
  } finally { await storage.close(context); }
}

const dir = await mkdtemp(join(tmpdir(), "owned-conversation-"));
try { console.log(JSON.stringify(await observe(join(dir, "owned.sqlite")), null, 2)); }
finally { await rm(dir, { recursive: true, force: true }); }
