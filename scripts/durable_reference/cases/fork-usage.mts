// Run from the Pi 1.12.0 snapshot root. Pi-derived MIT (c) 2025 Mario Zechner.
// See tests/fixtures/durable/UPSTREAM-LICENSE.txt.
import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { UsageDoc } from "@earendil-works/pi-durable";
import { recordUsage } from "./packages/durable/src/harness/usage.ts";
import { openNodeSqliteStorage } from "./packages/durable/src/storage/sqlite/node.ts";
import { context } from "./packages/durable/test/session-support.ts";
import { openTasks } from "./packages/durable/test/task-support.ts";

// The provider's reported cost.total deliberately differs from the component sum.
function usage(units: number) {
  return { input: units, output: 2 * units, cacheRead: 3 * units, cacheWrite: 4 * units,
    totalTokens: 10 * units, cost: { input: units, output: 2 * units, cacheRead: 3 * units, cacheWrite: 4 * units, total: 7 * units } };
}

async function observe(path: string) {
  const open = async () => (await openTasks(await openNodeSqliteStorage(path), [])).harness;
  const first = await open();
  const scopes = await (async () => {
    const root = await first.root(context);
    const point = await root.commit(async tx => {
      await recordUsage(tx, root.id, "models", "fixture/model", usage(2));
      await recordUsage(tx, root.id, "tools", "fixture-tool", usage(7));
      return tx.appendEntry(root.id, { kind: "charged" });
    }, context);
    const fork = await root.fork(point.id, { ownership: { kind: "ownerless" } }, context);
    const atFork = await first.snapshot(UsageDoc, fork.id, context);
    assert.deepEqual(atFork, { models: {}, tools: {} });
    await fork.commit(tx => recordUsage(tx, fork.id, "models", "fixture/model", usage(3)), context);
    return { parent: root.id, child: fork.id, atFork };
  })().finally(() => first.close(context));
  const reopened = await open();
  try {
    const parent = await reopened.snapshot(UsageDoc, scopes.parent, context);
    const child = await reopened.snapshot(UsageDoc, scopes.child, context);
    const session = await reopened.usage(context);
    assert.deepEqual(parent, { models: { "fixture/model": usage(2) }, tools: { "fixture-tool": usage(7) } });
    assert.deepEqual(child, { models: { "fixture/model": usage(3) }, tools: {} });
    assert.deepEqual(session, { models: { "fixture/model": usage(5) }, tools: { "fixture-tool": usage(7) } });
    return { atFork: scopes.atFork, parent, child, session };
  } finally { await reopened.close(context); }
}

const dir = await mkdtemp(join(tmpdir(), "fork-usage-"));
try { console.log(JSON.stringify(await observe(join(dir, "usage.sqlite")), null, 2)); }
finally { await rm(dir, { recursive: true, force: true }); }
