// Run from the Pi 1.12.0 snapshot root. Pi-derived MIT (c) 2025 Mario Zechner.
// See tests/fixtures/durable/UPSTREAM-LICENSE.txt.
// Hooks of two extensions compose in extension order on a tool call and the
// provider request; a throwing hook is reported with its extension. The host
// dies inside afterTool after a first-writer memo and before the commit that
// stores the result; the reopened host replays the hooks with the memo, for a
// tool that is not replay-safe and for one that is (harness-tool-hooks' crash).
import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import {
  type AssistantMessage, fauxAssistantMessage, type FauxResponseStep, fauxText, fauxToolCall, type ToolResultMessage,
} from "@earendil-works/pi-ai";
import {
  defineExtension, defineTool, GenerationTask, hook, type Storage, ToolResultEntry, ToolTask,
} from "@earendil-works/pi-durable";
import { int, obj, opt } from "@earendil-works/pi-schema";
import { openNodeSqliteStorage } from "./packages/durable/src/storage/sqlite/node.ts";
import { allEntries, chatSetup, openChat, waitFor } from "./packages/durable/test/chat-support.ts";
import { context } from "./packages/durable/test/session-support.ts";

async function observe(path: string, replay: "safe" | "unsafe") {
  const setup = chatSetup();
  let host = 0;
  const log: string[][] = [[], []];
  const killed: Storage[] = [];
  let kill = () => {};
  let runs = 0;
  const say = (line: string) => log[host].push(line);
  setup.registry.install(defineExtension({
    name: "coding",
    tools: [defineTool({
      name: "keyed", description: "keyed", parameters: obj({ x: opt(int()) }), replay,
      execute: async () => { runs++; return { output: [{ type: "text", text: "actual fixture output" }] }; },
    })],
  }));
  setup.registry.install(defineExtension({
    name: "a",
    hooks: [
      hook(ToolTask, {
        beforeTool: (call) => { say(`a:beforeTool x=${call.arguments.x}`); return { arguments: { x: 2 } }; },
        afterTool: (call, result) => {
          say(`a:afterTool ${result.diagnostics?.[0]?.code ?? null}`);
          throw new Error("a broke");
        },
      }),
      hook(GenerationTask, { beforeProviderRequest: () => { say("a:beforeProviderRequest"); } }),
    ],
  }));
  setup.registry.install(defineExtension({
    name: "b",
    hooks: [
      hook(ToolTask, {
        beforeTool: (call) => { say(`b:beforeTool x=${call.arguments.x}`); },
        afterTool: async (call, result, api, ctx) => {
          const winner = await api.memo<string>("decision", host === 0 ? "first" : "second", ctx);
          say(`b:afterTool ${result.diagnostics?.[0]?.code ?? null} ${winner}`);
          if (host === 0) { kill(); return new Promise<never>(() => {}); }
          const text = result.output.map((item) => (item.type === "text" ? item.text : "")).join("");
          return { ...result, output: [{ type: "text", text: `${winner}: ${text}` }] };
        },
      }),
      hook(GenerationTask, {
        beforeProviderRequest: () => { say("b:beforeProviderRequest"); throw new Error("b request"); },
      }),
    ],
  }));
  // pi-ai builds one provider body per request; the faux step passes it to the hooks as a real provider does.
  const step = (message: AssistantMessage): FauxResponseStep => async (_context, options, _state, model) => {
    await options!.onPayload!({ body: true }, model);
    return message;
  };
  setup.faux.setResponses([
    step(fauxAssistantMessage([fauxToolCall("keyed", { x: 1 }, { id: "c1" })], { stopReason: "toolUse" })),
    step(fauxAssistantMessage([fauxText("done")])),
  ]);

  const open = async () => {
    const inner = await openNodeSqliteStorage(path);
    let dead = false;
    // A crash: every later storage call of the dead host hangs.
    const storage = new Proxy(inner, {
      get(target, property) {
        const value = Reflect.get(target, property, target);
        if (typeof value !== "function") return value;
        return (...args: unknown[]) => (dead ? new Promise(() => {}) : value.apply(target, args));
      },
    });
    kill = () => { dead = true; killed.push(inner); };
    const opened = await openChat(storage, setup);
    opened.harness.resume();
    return opened;
  };
  const reports = () => setup.reports.map((error, at) =>
    [(error as Error).message, (setup.infos[at] as { extension?: string }).extension ?? null]);

  let opened = await open();
  const id = (await opened.root.submit({ type: "input", content: "go" }, context)).id;
  await waitFor(() => log[0].some((line) => line.startsWith("b:afterTool")));
  const first = { log: [...log[0]], reports: reports(), runs, providerCalls: setup.faux.state.callCount };
  setup.reports.length = 0;
  setup.infos.length = 0;

  host = 1;
  opened = await open();
  const status = (await (await opened.harness.submission(id, context))!.wait(context)).status;
  const entry = (await allEntries(opened.root)).find((each) => ToolResultEntry.is(each))!;
  const message = entry.model![0] as ToolResultMessage;
  const text = message.content.map((item) => (item.type === "text" ? item.text : "")).join("");
  const second = {
    log: log[1], reports: reports(), runs, providerCalls: setup.faux.state.callCount, status,
    result: { prefix: text.split(": ")[0], isError: message.isError,
      codes: ((entry.data as { diagnostics?: { code?: string }[] }).diagnostics ?? []).map((d) => d.code ?? null) },
  };
  await opened.harness.close(context);
  for (const storage of killed) await storage.close(context).catch(() => {});
  assert.equal(second.result.prefix, "first");
  assert.deepEqual(first.log.slice(2), ["a:beforeTool x=1", "b:beforeTool x=2", "a:afterTool null", "b:afterTool null first"]);
  assert.deepEqual(first.reports, [["b request", "b"], ["a broke", "a"]]);
  assert.equal(second.runs, replay === "safe" ? 2 : 1);
  return { replay, first, second };
}

const dir = await mkdtemp(join(tmpdir(), "hook-memo-replay-"));
try {
  const observed = [];
  for (const replay of ["unsafe", "safe"] as const) observed.push(await observe(join(dir, `${replay}.sqlite`), replay));
  console.log(JSON.stringify(observed, null, 2));
} finally { await rm(dir, { recursive: true, force: true }); }
