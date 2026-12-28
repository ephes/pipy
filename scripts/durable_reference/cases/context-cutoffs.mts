// Run from the Pi 1.12.0 snapshot root. Pi-derived MIT (c) 2025 Mario Zechner.
// See tests/fixtures/durable/UPSTREAM-LICENSE.txt.
// harness-context derivation at every cutoff of one root conversation on Node
// SQLite: interleaved tool rounds, a pi.system entry, edits, a reset and a
// compaction summary, written across three close/reopen stages. Entry IDs are
// replaced by their labels, since IDs are store sequences.
import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createModels, type Message } from "@earendil-works/pi-ai";
import { type ContextView, createRegistry, type EntryDraft, type EntryRecord, Harness } from "@earendil-works/pi-durable";
import { openNodeSqliteStorage } from "./packages/durable/src/storage/sqlite/node.ts";
import { assistant, system, toolResult, user } from "./packages/durable/test/harness-support.ts";
import { context } from "./packages/durable/test/session-support.ts";

const labels = new Map<string, string>();
const label = (id: string | undefined) => (id === undefined ? null : labels.get(id) ?? `unknown:${id}`);

/** One line per message, with every field the derivation decides. */
function describe(message: Message): string {
  switch (message.role) {
    case "user":
      return `user:${message.content as string}`;
    case "assistant": {
      const text = message.content.find(part => part.type === "text");
      const calls = message.content.filter(part => part.type === "toolCall").map(part => part.id);
      return `assistant:${text?.type === "text" ? text.text : ""}:calls=${calls.join(",")}`;
    }
    case "toolResult": {
      const text = message.content.find(part => part.type === "text");
      const reason = (message.details as { reason?: string } | undefined)?.reason;
      return `result:${message.toolCallId}:${message.toolName}:${message.isError ? "error" : "ok"}:` +
        `${text?.type === "text" ? text.text : ""}${reason === undefined ? "" : `:${reason}`}`;
    }
    case "system":
      return "system:" + Object.entries(message.sections ?? {}).map(([k, v]) => `${k}=${v ?? "-"}`).join(",");
  }
  throw Error("unexpected message role");
}

function observe(view: ContextView) {
  return {
    head: label(view.head?.id),
    entries: view.entries.map(entry => label(entry.id)),
    contributions: view.contributions.map(part => part.map(describe)),
    messages: view.messages.map(describe),
  };
}

async function open(path: string) {
  const harness = await Harness.open(await openNodeSqliteStorage(path),
    { models: createModels(), registry: createRegistry(), now: () => 1000 }, context);
  const root = await harness.root(context);
  const append = async (name: string, draft: EntryDraft): Promise<EntryRecord> => {
    const entry = await root.commit(tx => tx.appendEntry(root.id, draft), context);
    labels.set(entry.id, name);
    return entry;
  };
  const message = (name: string, model: Message, kind: string) => append(name, { kind, model: [model] });
  return { harness, root, append, message };
}

const directory = await mkdtemp(join(tmpdir(), "pipy-context-cutoffs-"));
const path = join(directory, "context.sqlite");
const ids: Record<string, string> = {};
const current: Record<string, ReturnType<typeof observe>> = {};
let cutoffs: Record<string, ReturnType<typeof observe>> = {};
let history: (string | null)[] = [];
try {
  // Stage 1: two tool rounds, the second cut short by a user message.
  let host = await open(path);
  for (const [name, model, kind] of [
    ["one", user("one"), "pi.user"],
    ["system", system({ preamble: "P", style: "terse" }), "pi.system"],
    ["round1", assistant("round 1", { calls: ["a", "b"] }), "pi.assistant"],
    ["resultB", toolResult("b"), "pi.tool-result"],
    ["steer", user("steer"), "pi.user"],
    ["resultA", toolResult("a"), "pi.tool-result"],
    ["round2", assistant("round 2", { calls: ["c"] }), "pi.assistant"],
    ["cut", user("cut short"), "pi.user"],
  ] as const) ids[name] = (await host.message(name, model, kind)).id;
  current.stage1 = observe(await host.root.context(context));
  await host.harness.close(context);

  // Stage 2: the late result, an edit replacing "steer" and one omitting "cut".
  host = await open(path);
  ids.resultC = (await host.message("resultC", toolResult("c"), "pi.tool-result")).id;
  ids.editSteer = (await host.append("editSteer",
    { kind: "edit", edits: [{ target: ids.steer!, action: "replace", messages: [user("steer v2")] }] })).id;
  ids.omitCut = (await host.append("omitCut", { kind: "edit", edits: [{ target: ids.cut!, action: "omit" }] })).id;
  current.stage2 = observe(await host.root.context(context));
  await host.harness.close(context);

  // Stage 3: a reset, a second system entry, a summary heading round 2 and a tail.
  host = await open(path);
  const reset = await host.append("reset", { kind: "reset", head: "self", model: [user("again")] });
  assert.equal(reset.head, reset.id);
  ids.reset = reset.id;
  ids.system2 = (await host.message("system2", system({ preamble: "P2", style: null }), "pi.system")).id;
  const summary = await host.append("summary", { kind: "summary", head: ids.round2!, model: [user("summary")] });
  ids.summary = summary.id;
  ids.tail = (await host.message("tail", user("tail"), "pi.user")).id;
  current.stage3 = observe(await host.root.context(context));
  await host.harness.close(context);

  // After the last reopen: the context at every entry and the raw history.
  host = await open(path);
  cutoffs = {};
  for (const [name, id] of Object.entries(ids)) {
    cutoffs[name] = observe(await host.root.context(context, { at: id }));
  }
  assert.deepEqual(observe(await host.root.context(context)), current.stage3);
  assert.deepEqual(cutoffs.cut, current.stage1);
  assert.deepEqual(cutoffs.omitCut, current.stage2);
  const page = await host.root.entries({}, 1000, undefined, context);
  assert.equal(page.next, undefined, "History page incomplete");
  history = [...page.items].reverse().map(entry => label(entry.id));
  await host.harness.close(context);
} finally {
  await rm(directory, { recursive: true, force: true });
}
console.log(JSON.stringify({ current, cutoffs, history }, null, 2));
