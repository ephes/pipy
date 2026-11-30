// Run from the pinned reference runner's snapshot (see the evidence ledger).
// Pi-derived MIT (c) 2025 Mario Zechner. See tests/fixtures/durable/UPSTREAM-LICENSE.txt.
import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { BACKGROUND_CONTEXT } from "@earendil-works/chord/context";
import { MemoryStorage } from "./packages/durable/src/storage/memory.ts";
import { openNodeSqliteStorage } from "./packages/durable/src/storage/sqlite/node.ts";
import { createStorageConformance } from "./packages/durable/src/testing/storage-conformance.ts";
import type { CommitResult, DocumentId, DocumentPoint, Seq, Storage, StoredDocument } from "./packages/durable/src/types.ts";

const name = "resolves a batched copy against the state the earlier batches left";
type Receipt = { index: number; seq: Seq };
async function observe(storage: Storage) {
  const commits: (CommitResult & { receipts: Receipt[] })[] = [];
  const documents: { id: DocumentId; at: DocumentPoint; value?: StoredDocument["value"] }[] = [];
  const commit: Storage["commit"] = async (batches, receive, context) => {
    const receipts: Receipt[] = [];
    const result = await storage.commit(batches, (index, seq) => {
      receipts.push({ index, seq });
      receive(index, seq);
    }, context);
    commits.push({ receipts, stored: result.stored, refused: result.refused instanceof Error
      ? result.refused.message : result.refused });
    return result;
  };
  const document: Storage["document"] = async (id, at, context) => {
    const row = await storage.document(id, at, context);
    documents.push({ id, at, value: row?.value });
    return row;
  };
  const recording = new Proxy(storage, { get(target, key) {
    if (key === "commit") return commit;
    if (key === "document") return document;
    const value = Reflect.get(target, key, target);
    return typeof value === "function" ? value.bind(target) : value;
  } });
  const cases = createStorageConformance({
    assertions: {
      ok: assert.ok, strictEqual: assert.strictEqual, deepEqual: assert.deepStrictEqual,
      partialDeepEqual: assert.partialDeepStrictEqual,
      greaterThan: (a, b) => assert.ok(a > b),
      rejects: (p, message) => assert.rejects(p, e => e instanceof Error && e.message.includes(message)),
    },
    withStorage: use => use(recording),
  });
  try {
    const selected = cases.filter(c => c.name === name);
    assert.equal(selected.length, 1);
    await selected[0].run();
    return { commits, documents };
  } finally {
    await storage.close(BACKGROUND_CONTEXT);
  }
}

const dir = await mkdtemp(join(tmpdir(), "batch-copy-"));
try {
  const memory = await observe(new MemoryStorage());
  const sqlite = await observe(await openNodeSqliteStorage(join(dir, "store.sqlite")));
  console.log(JSON.stringify({ case: name, memory, sqlite }, null, 2));
} finally {
  await rm(dir, { recursive: true, force: true });
}
