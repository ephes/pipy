// Run from the Pi 1.12.0 snapshot root. Pi-derived MIT (c) 2025 Mario Zechner.
// See tests/fixtures/durable/UPSTREAM-LICENSE.txt.
// DE34e, phase tool-search-v1: the scenarios of Pi's tool-search.test.ts (and
// the tool's thrown errors and limits) over the faux provider, each on
// MemoryStorage and on Node SQLite; the SQLite transcript is read again after
// a reopen. The trace records each request's offered tool names, the
// tool_search declaration the model receives, the observations the test makes
// (offered, deferred and callable tools, modelTools), every tool result (text,
// isError, details, diagnostic codes), the pi.system tool changes, the pi.tool
// task endings and the Harness reports. The case refuses to print when Memory
// and SQLite differ. tests/durable/test_tool_search_comparison.py runs the same
// steps natively and compares (tests/fixtures/durable/tool-search-v1.expected.json).
import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import {
  type AssistantMessage, fauxAssistantMessage, type FauxResponseStep, fauxText, fauxToolCall, getCurrentTools,
  type ToolResultMessage,
} from "@earendil-works/pi-ai";
import {
  AgentDoc, type Conversation, defineExtension, defineTool, type EntryRecord, type Harness, type JsonObject, MemoryStorage,
  type Storage, type ToolRegistration,
} from "@earendil-works/pi-durable";
import { num, obj, opt } from "@earendil-works/pi-schema";
import { createToolSearchExtension } from "./packages/durable/src/tool-search/index.ts";
import { openNodeSqliteStorage } from "./packages/durable/src/storage/sqlite/node.ts";
import { allEntries, type ChatSetup, chatSetup, openChat } from "./packages/durable/test/chat-support.ts";
import { addTool } from "./packages/durable/test/harness-support.ts";
import { context } from "./packages/durable/test/session-support.ts";

function tool(name: string, description: string, extra: Partial<ToolRegistration> = {}): ToolRegistration {
  return defineTool({
    name, description, parameters: obj({ number: opt(num({ description: "Issue number" })) }),
    execute: async () => ({ output: [{ type: "text", text: `${name} ran` }] }), ...extra,
  });
}
const DONE = fauxAssistantMessage([fauxText("done")]);
const call = (name: string, args: JsonObject = {}, id = "c1"): AssistantMessage =>
  fauxAssistantMessage([fauxToolCall(name, args, { id })], { stopReason: "toolUse" });

type Trace = {
  requests: string[][];
  declaration: unknown;
  steps: [string, unknown][];
  results: unknown[];
  system: unknown[];
  toolTasks: unknown[];
  reports: string[];
};

/** `alpha`, the deferred `github_get_issue` and `github_list_repos`, then `omega`, and `tool_search` last. */
function setup(trace: Trace): ChatSetup {
  const chat = chatSetup();
  addTool(chat.registry, tool("alpha", "Alpha tool"));
  addTool(chat.registry, tool("github_get_issue", "Get a GitHub issue by number", { deferred: true }));
  addTool(chat.registry, tool("github_list_repos", "List the repositories of a user", { deferred: true }));
  addTool(chat.registry, tool("omega", "Omega tool"));
  chat.registry.install(createToolSearchExtension());
  return chat;
}

/** Each faux answer records the tool names of the request it answers, and the tool_search declaration once. */
function answers(trace: Trace, messages: AssistantMessage[]): FauxResponseStep[] {
  return messages.map((message) => (request) => {
    const tools = getCurrentTools(request.messages);
    trace.requests.push(tools.map((each) => each.name));
    const search = tools.find((each) => each.name === "tool_search");
    if (trace.declaration === null && search !== undefined) {
      trace.declaration = { name: search.name, description: search.description, parameters: search.parameters };
    }
    return message;
  });
}

type Chat = { harness: Harness; root: Conversation; chat: ChatSetup; trace: Trace; open: () => Promise<Storage> };

const names = (tools: readonly { name: string }[]) => tools.map((each) => each.name);

async function step(c: Chat, label: string): Promise<void> {
  const agent = await c.root.agent(context);
  c.trace.steps.push([label, {
    offered: names(agent.tools), deferred: names(agent.deferred), callable: names(agent.callable),
    modelTools: (await c.harness.snapshot(AgentDoc, c.root.id, context))?.modelTools ?? null,
  }]);
}

async function offered(c: Chat, conversation: Conversation, label: string): Promise<void> {
  c.trace.steps.push([label, { offered: names((await conversation.agent(context)).tools) }]);
}

async function submit(c: Chat, content: string, messages: AssistantMessage[]): Promise<void> {
  c.chat.faux.setResponses(answers(c.trace, messages));
  await (await c.root.submit({ type: "input", content }, context)).wait(context);
}

/** The transcript facts of a conversation: tool results, pi.system tool changes, pi.tool task endings. */
async function transcript(harness: Harness, root: Conversation) {
  const entries: EntryRecord[] = await allEntries(root);
  const results = entries.filter((entry) => entry.kind === "pi.tool-result").map((entry) => {
    const message = entry.model![0] as ToolResultMessage & { diagnostics?: { code?: string }[] };
    return {
      text: message.content.map((item) => (item.type === "text" ? item.text : `[${item.type}]`)).join(""),
      isError: message.isError,
      details: message.details ?? null,
    };
  });
  const system = entries.filter((entry) => entry.kind === "pi.system").map((entry) => {
    const message = entry.model![0] as { toolsAdded?: { name: string }[]; toolsRemoved?: { name: string }[] };
    return {
      added: message.toolsAdded === undefined ? null : names(message.toolsAdded),
      removed: message.toolsRemoved === undefined ? null : names(message.toolsRemoved),
    };
  });
  const tasks = await harness.commit((tx) => tx.scanTasks({ conversationId: root.id }, 100), context);
  const toolTasks = tasks.items.filter((task) => task.kind === "pi.tool").sort((a, b) => a.id - b.id)
    .map((task) => (task.state.status === "terminal" ? task.state.outcome.status : task.state.status));
  return { results, system, toolTasks };
}

type Scenario = (c: Chat) => Promise<void>;

const scenarios: Record<string, Scenario> = {
  // "offers a deferred tool only once tool_search loads it, by appending its declaration"
  "offers-after-load": async (c) => {
    await step(c, "before");
    await submit(c, "go", [call("tool_search", { query: "github issue", limit: 1 }), call("github_get_issue", { number: 42 }, "c2"), DONE]);
    await step(c, "after");
  },
  // "appends each loaded tool in load order, not registry order"
  "load-order": async (c) => {
    await submit(c, "go", [call("tool_search", { query: "repositories", limit: 1 }), call("tool_search", { query: "issue", limit: 1 }, "c2"), DONE]);
    await step(c, "after");
  },
  // "records loads by name: unknown and non-deferred names change nothing, remove wins, and a load lifts it"
  "loads-by-name": async (c) => {
    await submit(c, "go", [call("grow"), DONE]);
    await step(c, "grown");
    const [getIssue] = (await c.root.agent(context)).callable.filter((each) => each.name === "github_get_issue");
    await c.root.configure({ modelTools: { remove: [getIssue!], add: [getIssue!] } }, context);
    await step(c, "removed");
    await submit(c, "again", [call("grow", {}, "c2"), DONE]);
    await step(c, "lifted");
  },
  // "keeps a loaded tool when its extension is gone for a while, and appends to an explicit array"
  "extension-gone": async (c) => {
    await submit(c, "go", [call("tool_search", { query: "github issue", limit: 1 }), DONE]);
    c.chat.registry.install(defineExtension({ name: "tool:github_get_issue", tools: [] }));
    await step(c, "gone");
    const issue = tool("github_get_issue", "Get a GitHub issue by number", { deferred: true });
    c.chat.registry.install(defineExtension({ name: "tool:github_get_issue", tools: [issue] }));
    await step(c, "back");
    const agent = await c.root.agent(context);
    const alpha = agent.tools.find((each) => each.name === "alpha")!;
    const search = agent.tools.find((each) => each.name === "tool_search")!;
    await c.root.configure({ modelTools: [alpha, search] }, context);
    await step(c, "explicit");
    await submit(c, "more", [call("tool_search", { query: "repositories", limit: 1 }, "c2"), DONE]);
    await step(c, "appended");
  },
  // "keeps loaded tools per branch and in the baseline after a reset"
  "branches-and-reset": async (c) => {
    await submit(c, "go", [call("tool_search", { query: "github issue", limit: 1 }), DONE]);
    const entries = await allEntries(c.root);
    const before = await c.root.fork(entries[0]!.id, { ownership: { kind: "ownerless" } }, context);
    const after = await c.root.fork(entries.at(-1)!.id, { ownership: { kind: "ownerless" } }, context);
    await offered(c, before, "fork-before");
    await offered(c, after, "fork-after");
    await c.root.reset(undefined, context);
    await submit(c, "fresh", [DONE]);
    await step(c, "reset");
  },
  // "finds nothing for an unrelated query and loads nothing"
  "no-match": async (c) => {
    await submit(c, "go", [call("tool_search", { query: "weather forecast" }), DONE]);
    await step(c, "after");
  },
  // The thrown errors and limits of tool-search.ts: an empty or blank query, a limit that is not a positive
  // integer, the integer limit 2 and an extra argument (the schema is open).
  errors: async (c) => {
    await submit(c, "go", [
      call("tool_search", { query: "" }),
      call("tool_search", { query: " \t" }, "c2"),
      call("tool_search", { query: "issue", limit: 0 }, "c3"),
      call("tool_search", { query: "issue", limit: -2 }, "c4"),
      call("tool_search", { query: "issue", limit: 1.5 }, "c5"),
      call("tool_search", { query: "github", limit: 2, verbose: true }, "c6"),
      DONE,
    ]);
    await step(c, "after");
  },
};

async function run(kind: "memory" | "sqlite", dir: string, name: string, scenario: Scenario): Promise<Trace> {
  const trace: Trace = { requests: [], declaration: null, steps: [], results: [], system: [], toolTasks: [], reports: [] };
  const chat = setup(trace);
  if (name === "loads-by-name") {
    addTool(chat.registry, defineTool({
      name: "grow", description: "grow", parameters: obj({}),
      execute: async () => ({ output: [], control: { addTools: ["github_get_issue", "alpha", "ghost"] } }),
    }));
  }
  const memory = new MemoryStorage();
  const path = join(dir, `${name}.sqlite`);
  const open = async (): Promise<Storage> => (kind === "memory" ? memory : await openNodeSqliteStorage(path));
  const { harness, root } = await openChat(await open(), chat);
  const c: Chat = { harness, root, chat, trace, open };
  await scenario(c);
  const live = await transcript(harness, root);
  await harness.close(context);
  if (kind === "sqlite") {
    const reopened = await openChat(await open(), chat);
    assert.deepEqual(await transcript(reopened.harness, reopened.root), live);
    await reopened.harness.close(context);
  }
  Object.assign(trace, live);
  trace.reports = chat.reports.map((error) => (error as Error).message);
  return trace;
}

const dir = await mkdtemp(join(tmpdir(), "tool-search-"));
try {
  const observed: Record<string, Record<string, Trace>> = {};
  for (const kind of ["memory", "sqlite"] as const) {
    observed[kind] = {};
    for (const [name, scenario] of Object.entries(scenarios)) observed[kind][name] = await run(kind, dir, name, scenario);
  }
  assert.deepEqual(observed.memory, observed.sqlite);
  console.log(JSON.stringify(observed.sqlite, null, 1));
} finally {
  await rm(dir, { recursive: true, force: true });
}
