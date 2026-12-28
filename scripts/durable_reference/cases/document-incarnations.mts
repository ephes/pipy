// Run from the Pi 1.12.0 snapshot root. Pi-derived MIT (c) 2025 Mario Zechner.
// See tests/fixtures/durable/UPSTREAM-LICENSE.txt.
import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { BACKGROUND_CONTEXT as ctx } from "@earendil-works/chord/context";
import { defineDoc, type EntryId } from "@earendil-works/pi-durable";
import { SessionImpl } from "./packages/durable/src/session/session.ts";
import { openNodeSqliteStorage } from "./packages/durable/src/storage/sqlite/node.ts";

const doc = defineDoc<{ value: string }>({
  kind: "test.incarnation", version: 1, scope: "conversation", history: "rewindable", fork: "asOf",
  initial: () => ({ value: "initial" }), checkpointWhen: () => false,
});

async function observe(path: string) {
  const open = async () => new SessionImpl(await openNodeSqliteStorage(path));
  const ownership = { kind: "ownerless" } as const;
  const setup = await open();
  const parent = await setup.commit(tx => tx.createConversation({ ownership }), ctx)
    .finally(() => setup.close(ctx));
  const points: EntryId[] = [];
  const stages = ["old", "updated", "retired", "new"];
  const current = [];
  for (const stage of stages) {
    const session = await open();
    try {
      current.push((await session.snapshot(doc, parent.id, ctx))?.value ?? null);
      points.push(await session.commit(async tx => {
        if (stage === "retired") await tx.retireDoc(doc, parent.id);
        else (await tx.doc(doc, parent.id)).value = stage;
        return (await tx.appendEntry(parent.id, { kind: stage })).id;
      }, ctx));
    } finally { await session.close(ctx); }
  }
  const reopened = await open();
  try {
    current.push((await reopened.snapshot(doc, parent.id, ctx))?.value ?? null);
    const forks = [];
    for (const at of points) {
      const child = await reopened.commit(tx => tx.forkConversation(parent.id, at, { ownership }), ctx);
      forks.push((await reopened.snapshot(doc, child.id, ctx))?.value ?? null);
    }
    assert.deepEqual(current, [null, "old", "updated", null, "new"]);
    assert.deepEqual(forks, current.slice(1));
    return { current, forks };
  } finally { await reopened.close(ctx); }
}

const dir = await mkdtemp(join(tmpdir(), "document-incarnations-"));
try { console.log(JSON.stringify(await observe(join(dir, "documents.sqlite")), null, 2)); }
finally { await rm(dir, { recursive: true, force: true }); }
