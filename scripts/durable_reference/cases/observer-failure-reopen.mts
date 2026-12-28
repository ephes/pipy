// Run at the root of the literal Pi 1.12.0 reference snapshot.
// Pi-derived MIT (c) 2025 Mario Zechner. See tests/fixtures/durable/UPSTREAM-LICENSE.txt.
import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { BACKGROUND_CONTEXT as ctx } from "@earendil-works/chord/context";
import { SessionImpl } from "./packages/durable/src/session/session.ts";
import { openNodeSqliteStorage } from "./packages/durable/src/storage/sqlite/node.ts";
import type { CommitPublication, ReportInfo } from "./packages/durable/src/types.ts";

async function observe(path: string, lostAck: boolean) {
  const observerError = new Error("own observer failed");
  const storageError = new Error("lost acknowledgement");
  function source(error: unknown) {
    if (error === observerError) return "observer";
    assert.equal(error, storageError);
    return "storage";
  }
  const events: string[] = [];
  class ReportingSession extends SessionImpl {
    override report(error: unknown, info: ReportInfo) {
      events.push(`${info.kind}:${source(error)}`);
    }
  }

  const storage = await openNodeSqliteStorage(path);
  const session = new ReportingSession(storage);
  const publications: CommitPublication[] = [];
  try {
    const conversation = await session.commit(tx => tx.createConversation({ ownership: { kind: "ownerless" } }), ctx);
    session.followCommits(() => {
      events.push("own");
      throw observerError;
    });
    session.observeCommits({
      advance(publication) {
        events.push("host");
        publications.push(publication);
      },
      end() {},
    });
    if (lostAck) {
      const commit = storage.commit.bind(storage);
      storage.commit = async (...args) => {
        await commit(...args);
        throw storageError;
      };
    }
    const appending = session.commit(tx => tx.appendEntry(conversation.id, { kind: "note", data: { n: 7 } }), ctx);
    const returned = lostAck
      ? await assert.rejects(appending, e => e === storageError).then(() => null)
      : (await appending).id;
    const end = await session.closed;
    assert.equal(end.kind, "failed");
    assert.equal(publications.length, 1);
    const publication = publications[0];
    const entries = publication.changes.filter(change => change.type === "entry");
    assert.equal(entries.length, 1);
    const reopened = await openNodeSqliteStorage(path);
    try {
      const lookup = await reopened.entry(conversation.id, entries[0].value.id, ctx);
      assert.ok(lookup);
      assert.deepEqual(lookup.entry, entries[0].value);
      assert.equal(lookup.commitSeq, publication.seq);
      return { returned, events, end: [end.kind, source(end.error)], entry: lookup.entry, seq: lookup.commitSeq };
    } finally {
      await reopened.close(ctx);
    }
  } finally {
    await session.close(ctx);
  }
}

const dir = await mkdtemp(join(tmpdir(), "observer-reopen-"));
try {
  const stored = await observe(join(dir, "stored.sqlite"), false);
  const lostAck = await observe(join(dir, "lost-ack.sqlite"), true);
  console.log(JSON.stringify({ stored, lostAck }, null, 2));
} finally {
  await rm(dir, { recursive: true, force: true });
}
