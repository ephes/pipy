// Run from the Pi 1.12.0 snapshot root. Pi-derived MIT (c) 2025 Mario Zechner.
// See tests/fixtures/durable/UPSTREAM-LICENSE.txt.
// DE24e2b: who may call a registry tool (harness-callers), the structured output
// a nested caller gets and the model's view of it (harness-structured-output),
// and arguments of a TypeBox-shaped parameter schema reaching execute()
// (tool-args-typebox, observed at run time). Every scenario runs on MemoryStorage
// and on Node SQLite; the SQLite transcript is read again after a reopen.
import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { type AssistantMessage, fauxAssistantMessage, fauxText, fauxToolCall, type ToolResultMessage }
  from "@earendil-works/pi-ai";
import {
  defineTool, MemoryStorage, type NestedToolExecutionResult, type Storage, type ToolExecutionResult,
  type ToolRegistration, ToolResultEntry,
} from "@earendil-works/pi-durable";
import { num, obj } from "@earendil-works/pi-schema";
import { openNodeSqliteStorage } from "./packages/durable/src/storage/sqlite/node.ts";
import { addTool } from "./packages/durable/test/harness-support.ts";
import { allEntries, chatSetup, openChat } from "./packages/durable/test/chat-support.ts";
import { context } from "./packages/durable/test/session-support.ts";

const Count = obj({ count: num() });
const DONE = fauxAssistantMessage([fauxText("done")]);
const call = (name: string, args: Record<string, unknown> = {}): AssistantMessage =>
  fauxAssistantMessage([fauxToolCall(name, args, { id: "c1" })], { stopReason: "toolUse" });

function tool(name: string, extra: Partial<ToolRegistration> = {}): ToolRegistration {
  return defineTool({
    name, description: name, parameters: obj({}),
    execute: async () => ({ output: [{ type: "text", text: `${name} ran` }] }), ...extra,
  });
}
const returning = (name: string, result: ToolExecutionResult, extra: Partial<ToolRegistration> = {}) =>
  tool(name, { execute: async () => result, ...extra });

const nestedView = (result: NestedToolExecutionResult) => ({
  isError: result.isError,
  value: result.structuredOutput === undefined ? "absent" : result.structuredOutput,
  codes: (result.diagnostics ?? []).map((d) => d.code ?? null),
});

type Scenario = {
  tools: ToolRegistration[];
  calls: AssistantMessage;
  probe?: [string, Record<string, unknown>][];
  configure?: Record<string, unknown>;
};

async function run(kind: "memory" | "sqlite", dir: string, name: string, scenario: Scenario) {
  const setup = chatSetup();
  const received: [string, ReturnType<typeof nestedView>][] = [];
  const tools = [...scenario.tools];
  if (scenario.probe !== undefined) {
    const probe = scenario.probe;
    tools.push(defineTool({
      name: "probe", description: "probe", parameters: obj({}),
      execute: async (_args, api, callContext) => {
        for (const [called, args] of probe) received.push([called, nestedView(await api.executeTool(called, args, callContext))]);
        return {};
      },
    }));
  }
  for (const each of tools) addTool(setup.registry, each);
  setup.faux.setResponses([scenario.calls, DONE]);
  const path = join(dir, `${name}.sqlite`);
  const open = async (): Promise<Storage> => (kind === "memory" ? memory : await openNodeSqliteStorage(path));
  const memory = new MemoryStorage();
  let { harness, root } = await openChat(await open(), setup);
  if (scenario.configure !== undefined) {
    const byName = (names: string[]) => names.map((each) => tools.find((t) => t.name === each)!);
    const change: Record<string, unknown> = {};
    for (const [key, value] of Object.entries(scenario.configure)) {
      change[key] = Array.isArray(value) ? byName(value as string[])
        : value !== null && typeof value === "object"
          ? Object.fromEntries(Object.entries(value).map(([k, v]) => [k, byName(v as string[])]))
          : value;
    }
    await root.configure(change as never, context);
  }
  const agent = await root.agent(context);
  const offered = agent.tools.map((each) => each.name);
  const callable = agent.callable.map((each) => each.name);
  await (await root.submit({ type: "input", content: "go" }, context)).wait(context);
  const transcript = async () => (await allEntries(root)).filter((e) => ToolResultEntry.is(e)).map((entry) => {
    const message = entry.model![0] as ToolResultMessage;
    return {
      isError: message.isError,
      text: message.content.map((item) => (item.type === "text" ? item.text : `[${item.type}]`)).join(""),
    };
  });
  const live = await transcript();
  await harness.close(context);
  if (kind === "sqlite") {
    ({ harness, root } = await openChat(await open(), setup));
    assert.deepEqual(await transcript(), live);
    await harness.close(context);
  }
  const reports = setup.reports.map((error) => (error as Error).message);
  return { offered, callable, received, model: live, reports };
}

// TypeBox 1.x shapes as tool-args-typebox declares them: durable reads them as JSON schema.
const typebox = {
  "~kind": "Object", type: "object",
  properties: {
    path: { "~kind": "String", type: "string" },
    offset: { "~kind": "Integer", type: "integer", "~optional": true },
    tags: { "~kind": "Array", type: "array", items: { "~kind": "String", type: "string" } },
  },
  required: ["path", "tags"],
};

function scenarios(seen: unknown[]): Record<string, Scenario> {
  return {
    // harness-callers: "offers the model only tools it may call, ..."
    callers: {
      tools: [tool("script", { callers: ["model"] }), tool("hidden", { callers: ["tools"] }), tool("both")],
      calls: call("probe"),
      probe: [["script", {}], ["hidden", {}], ["both", {}]],
    },
    // harness-callers: "never offers a tool that is not enabled, nor lets tools call it"
    enabled: {
      tools: [tool("read"), tool("bash")],
      calls: call("probe"),
      probe: [["bash", {}], ["read", {}]],
      configure: { tools: { remove: ["bash"] }, modelTools: ["bash", "probe"] },
    },
    // harness-callers: "answers a model-issued call of a tool it was not offered as unavailable"
    unoffered: { tools: [tool("read"), tool("bash")], calls: call("bash"), configure: { modelTools: ["read"] } },
    // harness-structured-output, nested callers.
    nested: {
      tools: [
        returning("one", { output: [{ type: "text", text: "one" }] }),
        returning("empty", { output: [] }),
        returning("counter", { output: [{ type: "text", text: "3 things" }], structuredOutput: { count: 3 } },
          { structuredOutputSchema: Count }),
        returning("wrong", { structuredOutput: { count: "three" } as never }, { structuredOutputSchema: Count }),
        returning("missing", { output: [] }, { structuredOutputSchema: Count }),
        returning("undeclared", { structuredOutput: { count: 3 } }),
        returning("bad", { output: [{ type: "text", text: "bad" }], isError: true }),
        returning("fails", { output: [{ type: "text", text: "nope" }], isError: true }, { structuredOutputSchema: Count }),
        returning("kept", { output: [{ type: "text", text: "nope" }], structuredOutput: { count: 0 }, isError: true },
          { structuredOutputSchema: Count }),
        returning("long", { output: [{ type: "text", text: "a\nb\nc" }] }, { outputLimits: { maxLines: 1 } }),
      ],
      calls: call("probe"),
      probe: ["one", "empty", "counter", "wrong", "missing", "undeclared", "bad", "fails", "kept", "long", "absent"]
        .map((name) => [name, {}]),
    },
    // harness-structured-output, the model's calls: the value never reaches the model.
    modelCounter: {
      tools: [returning("counter", { output: [{ type: "text", text: "3 things" }], structuredOutput: { count: 3 } },
        { structuredOutputSchema: Count })],
      calls: call("counter"),
    },
    modelWrong: {
      tools: [returning("wrong", { output: [{ type: "text", text: "w" }], structuredOutput: { count: "three" } as never },
        { structuredOutputSchema: Count })],
      calls: call("wrong"),
    },
    modelFails: {
      tools: [returning("fails", { output: [{ type: "text", text: "nope" }], isError: true }, { structuredOutputSchema: Count })],
      calls: call("fails"),
    },
    // tool-args-typebox, at run time: the model's and a caller's arguments reach execute().
    typebox: {
      tools: [defineTool({
        name: "read", description: "Reads a file", parameters: typebox as never,
        execute: async (args) => { seen.push(args); return { output: [{ type: "text", text: "read ran" }] }; },
      })],
      calls: call("read", { path: "src/a.ts", tags: ["x"] }),
    },
    typeboxNested: {
      tools: [defineTool({
        name: "read", description: "Reads a file", parameters: typebox as never,
        execute: async (args) => { seen.push(args); return { output: [{ type: "text", text: "read ran" }] }; },
      })],
      calls: call("probe"),
      probe: [["read", { path: "b", offset: 2, tags: [] }], ["read", { path: "c" }]],
    },
  };
}

const dir = await mkdtemp(join(tmpdir(), "tool-callers-structured-"));
try {
  const observed: Record<string, unknown> = {};
  for (const kind of ["memory", "sqlite"] as const) {
    const seen: unknown[] = [];
    const out: Record<string, unknown> = {};
    for (const [name, scenario] of Object.entries(scenarios(seen))) {
      out[name] = await run(kind, dir, name, scenario);
    }
    out.typeboxArguments = seen;
    observed[kind] = out;
  }
  assert.deepEqual(observed.memory, observed.sqlite);
  console.log(JSON.stringify(observed.sqlite, null, 2));
} finally { await rm(dir, { recursive: true, force: true }); }
