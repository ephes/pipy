// Run from the Pi 1.12.0 snapshot root. Pi-derived MIT (c) 2025 Mario Zechner.
// See tests/fixtures/durable/UPSTREAM-LICENSE.txt.
// P28 traces (DE28f): a document observer, a folded document watch, a
// windowed conversation view and the task graph, each on MemoryStorage and on
// Node SQLite, and a document observer and a conversation view attached to a
// reopened SQLite file.
// Every call is recorded as Pi gives it, except pi.provider's random
// sessionId. Pi's Harness creates its built-in documents with a conversation.
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import type { JsonValue } from "@earendil-works/chord";
import {
  createRegistry, defineDoc, defineExtension, defineTask, MemoryStorage, type Storage,
  UsageDoc,
} from "@earendil-works/pi-durable";
import { SessionImpl } from "./packages/durable/src/session/session.ts";
import { openNodeSqliteStorage } from "./packages/durable/src/storage/sqlite/node.ts";
import { context, onValue } from "./packages/durable/test/session-support.ts";
import { aborted, deferred, eventually, openTasks } from "./packages/durable/test/task-support.ts";

const never = () => false;
const Counter = defineDoc<{ count: number; name?: string }>({
  kind: "test.p28.counter", version: 1, scope: "session", initial: () => ({ count: 0 }), checkpointWhen: never,
});
const Note = defineDoc<{ lines: string[] }>({
  kind: "test.p28.note", version: 1, scope: "conversation", history: "latest", fork: "initial",
  initial: () => ({ lines: [] }), checkpointWhen: never,
});
const Step = defineTask<null, { phase: "run" }, JsonValue>({
  name: "test.p28.step", version: 1, initial: () => ({ phase: "run" }),
  // Blocks until the close aborts it, so the graph shows no run-dependent frame.
  phases: { run: (_task, runtime) => aborted(runtime.signal) },
});

type Open = () => Promise<Storage>;
const flush = () => new Promise((resolve) => setTimeout(resolve, 0));

// pi.provider's sessionId is a random UUID; it is the only value replaced.
function docsTree(docs: any): unknown {
  const provider = docs["pi.provider"];
  if (provider === undefined || typeof provider.sessionId !== "string") return docs;
  return { ...docs, "pi.provider": { ...provider, sessionId: "<uuid>" } };
}

function viewTree(value: any): unknown {
  return {
    entries: value.entries,
    ...(value.before === undefined ? {} : { before: value.before }),
    docs: docsTree(value.docs),
  };
}

function viewOps(ops: readonly any[]): unknown {
  return ops.map((op) => (op[0] === "r" ? ["r", viewTree(op[1])] : op));
}

function endTree(end: any): unknown {
  return end.kind === "failed" || end.kind === "listener_error"
    ? { end: end.kind, error: String(end.error?.message ?? end.error) }
    : { end: end.kind };
}

async function documentObserver(open: Open) {
  const session = new SessionImpl(await open());
  const trace: unknown[] = [];
  const add = (by: number) => session.commit(async (tx) => { (await tx.doc(Counter)).count += by; }, context);
  const record = (label: string) => ({
    advance: (call: any) => { trace.push({ [label]: { value: call.value, ops: call.ops, retired: call.retired } }); },
    end: (end: any) => { trace.push({ [label]: endTree(end) }); },
  });
  trace.push({ absent: (await session.observeDoc(Counter, record("absent"), context)) === undefined });
  await add(1);
  const first = await session.observeDoc(Counter, record("first"), context);
  trace.push({ attached: first!.value });
  await add(2);
  await session.commit(async (tx) => { const doc = await tx.doc(Counter); doc.count += 1; doc.name = "n"; }, context);
  const conversation = await session.commit(
    async (tx) => (await tx.createConversation({ ownership: { kind: "ownerless" } })).id, context);
  await session.commit(async (tx) => { (await tx.doc(Note, conversation)).lines.push("other"); }, context);
  await session.commit((tx) => tx.retireDoc(Counter), context);
  await session.commit(async (tx) => { (await tx.doc(Counter)).count = 5; }, context);
  const second = await session.observeDoc(Counter, record("second"), context);
  trace.push({ attached: second!.value });
  first!.detach();
  await add(1);
  await session.close(context);
  return { trace, session };
}

async function documentWatch(open: Open) {
  const session = new SessionImpl(await open());
  const trace: unknown[] = [];
  const conversation = await session.commit(
    async (tx) => (await tx.createConversation({ ownership: { kind: "ownerless" } })).id, context);
  const push = (line: string) =>
    session.commit(async (tx) => { (await tx.doc(Note, conversation)).lines.push(line); }, context);
  await push("a");
  const watch = (await session.watchDoc(Note, conversation, context))!;
  trace.push({ acquired: watch.value });
  const entered = deferred();
  const gate = deferred();
  let calls = 0;
  watch.start(onValue(async (call) => {
    trace.push({ call: { value: call.value, ops: call.ops, retired: call.retired } });
    calls += 1;
    if (calls === 1) { entered.resolve(); await gate.promise; }
  }));
  await push("b");
  await entered.promise;
  await push("c");
  await push("d");
  await session.commit((tx) => tx.retireDoc(Note, conversation), context);
  await push("e");
  gate.resolve();
  await eventually(() => calls === 2);
  trace.push({ stop: endTree(await watch.stop()) });
  const open2 = (await session.watchDoc(Note, conversation, context))!;
  open2.start(onValue(async () => {}));
  await session.close(context);
  trace.push({ close: endTree(await open2.closed) });
  return { trace };
}

async function conversationView(open: Open) {
  const storage = await open();
  const { harness } = await openTasks(storage, []);
  const trace: unknown[] = [];
  const conversation = await harness.commit(
    async (tx) => (await tx.createConversation({ ownership: { kind: "ownerless" } })).id, context);
  const append = (n: number) =>
    harness.commit(async (tx) => { await tx.appendEntry(conversation, { kind: "note", data: n }); }, context);
  await append(0);
  await append(1);
  await append(2);
  const observation = await harness.observeConversation(conversation, {
    advance: (call: any) => { trace.push({ call: { value: viewTree(call.value), ops: viewOps(call.ops) } }); },
    end: (end: any) => { trace.push(endTree(end)); },
  }, context, { min: 2, max: 3 });
  trace.push({ attached: viewTree(observation.value) });
  await append(3);
  await append(4);
  await harness.commit(async (tx) => {
    await tx.appendEntry(conversation, { kind: "note", data: 5 });
    (await tx.doc(UsageDoc, conversation)).tools["t"] = { calls: 1 } as any;
  }, context);
  await harness.commit(async (tx) => { await tx.doc(Note, conversation); }, context);
  await harness.close(context);
  return { trace };
}

async function taskGraph(open: Open) {
  const registry = createRegistry();
  const { harness } = await openTasks(await open(), [], { registry });
  const trace: unknown[] = [];
  const conversation = await harness.commit(
    async (tx) => (await tx.createConversation({ ownership: { kind: "ownerless" } })).id, context);
  const observation = await harness.observeTaskGraph({
    advance: (call: any) => { trace.push({ call: { value: call.value, ops: call.ops } }); },
    end: (end: any) => { trace.push(endTree(end)); },
  }, context);
  trace.push({ attached: observation.value });
  const task = await harness.commit(
    (tx) => tx.createTask(Step, null, { conversationId: conversation, ownership: { kind: "conversation" } }), context);
  await harness.commit(
    async (tx) => { await tx.createConversation({ ownership: { kind: "task", taskId: task } }); }, context);
  registry.install(defineExtension({ name: "p28", tasks: [Step] }));
  await eventually(() => trace.length > 3);
  await flush();
  await harness.close(context);
  return { trace };
}

async function sqlite(body: (open: Open) => Promise<{ trace: unknown[] }>) {
  const dir = await mkdtemp(join(tmpdir(), "pi-p28-"));
  try {
    const path = join(dir, "p28.sqlite");
    return await body(() => openNodeSqliteStorage(path));
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
}

async function reopened() {
  // A document observer and a conversation view attached to a reopened file.
  const dir = await mkdtemp(join(tmpdir(), "pi-p28-reopen-"));
  try {
    const path = join(dir, "p28.sqlite");
    const trace: unknown[] = [];
    let session = new SessionImpl(await openNodeSqliteStorage(path));
    const conversation = await session.commit(
      async (tx) => (await tx.createConversation({ ownership: { kind: "ownerless" } })).id, context);
    await session.commit(async (tx) => {
      (await tx.doc(Counter)).count = 3;
      await tx.appendEntry(conversation, { kind: "note", data: "stored" });
    }, context);
    await session.close(context);
    session = new SessionImpl(await openNodeSqliteStorage(path));
    const observation = await session.observeDoc(Counter, {
      advance: (call: any) => { trace.push({ doc: { value: call.value, ops: call.ops, retired: call.retired } }); },
      end: (end: any) => { trace.push({ doc: endTree(end) }); },
    }, context);
    trace.push({ attached: observation!.value });
    await session.commit(async (tx) => { (await tx.doc(Counter)).count += 1; }, context);
    await session.close(context);
    const { harness } = await openTasks(await openNodeSqliteStorage(path), []);
    const view = await harness.observeConversation(conversation, {
      advance: (call: any) => { trace.push({ view: { value: viewTree(call.value), ops: viewOps(call.ops) } }); },
      end: (end: any) => { trace.push({ view: endTree(end) }); },
    }, context, { min: 2, max: 3 });
    trace.push({ view: viewTree(view.value) });
    await harness.commit(async (tx) => { await tx.appendEntry(conversation, { kind: "note", data: "after" }); }, context);
    await harness.close(context);
    return { trace };
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
}

const memory: Open = async () => new MemoryStorage();
const result = {
  memory: {
    observer: (await documentObserver(memory)).trace,
    watch: (await documentWatch(memory)).trace,
    view: (await conversationView(memory)).trace,
    graph: (await taskGraph(memory)).trace,
  },
  sqlite: {
    observer: (await sqlite(documentObserver)).trace,
    watch: (await sqlite(documentWatch)).trace,
    view: (await sqlite(conversationView)).trace,
    graph: (await sqlite(taskGraph)).trace,
  },
  reopen: (await reopened()).trace,
};
process.stdout.write(`${JSON.stringify(result, null, 2)}\n`);
