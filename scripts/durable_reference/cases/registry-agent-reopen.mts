// Run from the Pi 1.12.0 snapshot root. Pi-derived MIT (c) 2025 Mario Zechner.
// See tests/fixtures/durable/UPSTREAM-LICENSE.txt.
// Registry replacement in place, uninstall and reinstall of extensions with tools,
// sections, wrappers and hooks, resolved for two conversations whose pi.agent
// documents are configured on Node SQLite and read back after each reopen.
import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { BACKGROUND_CONTEXT as ctx } from "@earendil-works/chord/context";
import {
  type AgentChange, type AgentState, type ConversationId, createRegistry, defineExtension, hook, section,
  type ToolRegistration, ToolTask, wrapSection, wrapTool,
} from "@earendil-works/pi-durable";
import { obj } from "@earendil-works/pi-schema";
import { addTools, AgentDoc, agentHooks, configure, resolveAgent, resolveSettings, sectionExtension, toolExtension }
  from "./packages/durable/src/harness/agent.ts";
import { SessionImpl } from "./packages/durable/src/session/session.ts";
import { openNodeSqliteStorage } from "./packages/durable/src/storage/sqlite/node.ts";

function tool(name: string, extra: Partial<ToolRegistration> = {}): ToolRegistration {
  return { name, description: `${name} tool`, parameters: obj({}), execute: async () => ({ output: [] }), ...extra };
}

// AgentChange lists take objects with a name, as Pi's configure maps them to names.
const n = (...names: string[]) => names.map((name) => ({ name }));
const hooks = (name: string) => [hook(ToolTask, { beforeTool: () => undefined, name } as never)];
const Coding = defineExtension({
  name: "coding",
  tools: [tool("read"), tool("bash"), tool("edit"), tool("index", { callers: ["tools"] })],
  sections: [section("preamble", () => "You code.", { tag: false }), section("cwd", () => "/repo")],
  hooks: hooks("coding"),
});
// The replacement keeps coding's position, drops edit and index, and adds a deferred write.
const Coding2 = defineExtension({
  name: "coding",
  tools: [tool("bash", { description: "bash v2" }), tool("read"), tool("write", { deferred: true })],
  sections: [section("preamble", () => "You code, v2.", { tag: false })],
  hooks: hooks("coding2"),
});
const Skills = defineExtension({
  name: "skills",
  tools: [tool("search", { deferred: true }), tool("bash", { description: "skills bash" })],
  sections: [section("skills", () => "S")],
  hooks: hooks("skills"),
});
const Timing = defineExtension({
  name: "timing",
  wraps: [
    wrapTool(tool("bash"), (inner) => ({ ...inner, description: `${inner.description} (timed)` })),
    wrapTool(tool("write"), (inner) => ({ ...inner, name: "written" })),
    wrapSection("cwd", (inner) => ({ ...inner, render: async (input, c) => `${await inner.render(input, c)}!` })),
  ],
});

async function resolved(state: AgentState | undefined, registry: ReturnType<typeof createRegistry>) {
  const reports: string[] = [];
  const agent = resolveAgent(state, registry.snapshot(), resolveSettings({}), (error, extension) =>
    reports.push(`${extension}: ${(error as Error).message}`));
  const input = { conversationId: 1 as never, agent, env: undefined, shown: {},
    read: { snapshot: async () => undefined, snapshotAsOf: async () => undefined } };
  return {
    stored: state ?? null,
    extensions: agent.extensions.map((e) => e.name),
    tools: agent.tools.map((t) => [t.name, t.description]),
    callable: agent.callable.map((t) => t.name),
    deferred: agent.deferred.map((t) => t.name),
    sections: await Promise.all(agent.sections.map(async (s) =>
      [s.key, (await s.render(input as never, ctx)) ?? null, s.tag !== false])),
    bashFrom: toolExtension(agent, "bash") ?? null,
    cwdFrom: sectionExtension(agent, "cwd") ?? null,
    toolHooks: agentHooks(agent.extensions, "pi.tool").map((h) => [h.extension, (h.handlers as { name: string }).name]),
    reports,
  };
}

async function observe(path: string) {
  const registry = createRegistry();
  const open = async () => new SessionImpl(await openNodeSqliteStorage(path));
  const ownership = { kind: "ownerless" } as const;
  const setup = await open();
  const [a, b] = await setup.commit(async (tx) => {
    const first = await tx.createConversation({ ownership });
    const second = await tx.createConversation({ ownership });
    await configure(tx, first.id, { extensions: { remove: n("skills") }, tools: { remove: n("edit") },
      instructions: "Be terse." });
    await configure(tx, second.id, { extensions: n("skills", "coding", "timing"), modelTools: { add: n("search") } });
    return [first.id, second.id];
  }, ctx).finally(() => setup.close(ctx));

  const stages: [string, () => void, ((tx: never) => Promise<void>) | undefined][] = [
    ["installed", () => { for (const e of [Coding, Skills, Timing]) registry.install(e); }, undefined],
    ["replaced", () => registry.install(Coding2), async (tx) => {
      await configure(tx, a, { modelTools: { add: n("write") } } satisfies AgentChange);
    }],
    ["uninstalled", () => registry.uninstall(Skills), async (tx) => { await addTools(tx, b, ["edit", "write"]); }],
    ["reinstalled", () => registry.install(Skills), async (tx) => {
      await configure(tx, a, { extensions: null, tools: n("write", "read", "bash", "search") as never });
    }],
  ];
  const observed = [];
  for (const [stage, change, write] of stages) {
    change();
    if (write !== undefined) {
      const writer = await open();
      await writer.commit((tx) => write(tx as never), ctx).finally(() => writer.close(ctx));
    }
    const reader = await open();
    try {
      const stored = async (id: ConversationId) => (await reader.snapshot(AgentDoc, id, ctx)) as AgentState | undefined;
      observed.push({ stage, installed: registry.snapshot().installed().map((e) => e.name),
        a: await resolved(await stored(a), registry), b: await resolved(await stored(b), registry) });
    } finally { await reader.close(ctx); }
  }
  assert.deepEqual(observed.map((s) => s.installed),
    [["coding", "skills", "timing"], ["coding", "skills", "timing"], ["coding", "timing"], ["coding", "timing", "skills"]]);
  assert.deepEqual(observed[2].b.extensions, ["coding", "timing"]);
  assert.deepEqual(observed[3].b.extensions, ["skills", "coding", "timing"]);
  assert.deepEqual(observed[3].a.deferred, ["search"]);
  return observed;
}

const dir = await mkdtemp(join(tmpdir(), "registry-agent-reopen-"));
try { console.log(JSON.stringify(await observe(join(dir, "agent.sqlite")), null, 2)); }
finally { await rm(dir, { recursive: true, force: true }); }
