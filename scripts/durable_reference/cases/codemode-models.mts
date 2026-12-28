// Run from the Pi 1.12.0 snapshot root. Pi-derived MIT (c) 2025 Mario Zechner.
// See tests/fixtures/durable/UPSTREAM-LICENSE.txt.
// DE38c2, phase codemode-models-v1: the seven cases of Pi's codemode-models.test.ts through the faux chat, the real
// VM and Pi's own `test` provider (a classifier `judge` with a header, an image model `painter`), on MemoryStorage as
// the test runs them, and the generic-global restart trace of codemode.test.ts ("journals globals with their results
// and hands a replay the recorded ones") on Node SQLite, closed and reopened, with a replacement executor after the
// restart. Each case records what the script returned (its value, the unshown-image note, the spill marker, the image
// blocks), the details rows (id, name, status, error), the provider's request counts and high-water mark, the paid
// children (key, tool, effective model, outcome, the usage their result carries), the tools ledger of pi.usage and
// whether the planted header value appears anywhere in the result, the entries, the tasks or any stored commit.
// tests/durable/test_codemode_models_comparison.py runs the same scripts natively and compares
// (tests/fixtures/durable/codemode-models-v1.expected.json).
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import type { Context } from "@earendil-works/chord";
import {
  type AssistantImages, type ClassifierResult, createProvider, fauxAssistantMessage, fauxText, fauxToolCall,
  type MutableModels,
} from "@earendil-works/pi-ai";
import { CodemodeSandbox } from "@earendil-works/pi-codemode";
import {
  defineTool, type Harness, MemoryStorage, type Storage, ToolResultEntry, ToolTask, type ToolTaskInput, UsageDoc,
} from "@earendil-works/pi-durable";
import { obj } from "@earendil-works/pi-schema";
import { createCodemodeExtension, createCodemodeTool } from "./packages/durable/src/codemode/codemode.ts";
import type { ExecutionEnv } from "./packages/durable/src/env/index.ts";
import { NodeExecutionEnv } from "./packages/durable/src/env/node.ts";
import { openNodeSqliteStorage } from "./packages/durable/src/storage/sqlite/node.ts";
import { allEntries, type ChatSetup, chatSetup, openChat } from "./packages/durable/test/chat-support.ts";
import { addTool } from "./packages/durable/test/harness-support.ts";
import { context, documentValues, followCommits } from "./packages/durable/test/session-support.ts";
import { aborted, deferred } from "./packages/durable/test/task-support.ts";

const COST = { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 };
const USAGE = {
  input: 10, output: 2, cacheRead: 0, cacheWrite: 0, totalTokens: 12,
  cost: { input: 0.001, output: 0.0002, cacheRead: 0, cacheWrite: 0, total: 0.0012 },
};
const PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==";
// The planted header value (Pi's test plants "secret"): it must appear nowhere a script, the model or the store sees.
const PLANTED = "c2-planted-header-secret";

/** Pi's `modelsChat()`, with the planted header value. */
function modelsChat() {
  const setup = chatSetup();
  const calls = { classify: 0, images: 0, inFlight: 0, maxInFlight: 0 };
  const gate = { open: deferred(), atFour: false };
  gate.open.resolve();
  (setup.models as MutableModels).setProvider(
    createProvider({
      id: "test",
      auth: { apiKey: { name: "Test", resolve: async () => ({ auth: {} }) } },
      models: [
        {
          id: "judge", name: "Judge", api: "test-classifier", provider: "test", baseUrl: "https://example.invalid",
          input: ["text"], cost: COST, headers: { authorization: PLANTED }, type: "classifier", contextWindow: 1000,
        },
        {
          id: "painter", name: "Painter", api: "test-images", provider: "test", baseUrl: "https://example.invalid",
          input: ["text"], cost: COST, type: "image", output: ["image"],
        },
      ],
      classifiers: {
        "test-classifier": {
          classify: async (model, classifierContext): Promise<ClassifierResult> => {
            calls.classify++;
            if ((classifierContext.state as { fail?: boolean }).fail === true) {
              return {
                api: model.api, provider: model.provider, model: model.id, answers: {}, stopReason: "error",
                errorMessage: "quota exceeded", timestamp: 0,
              };
            }
            calls.inFlight++;
            calls.maxInFlight = Math.max(calls.maxInFlight, calls.inFlight);
            if (gate.atFour && calls.inFlight === 4) setTimeout(() => gate.open.resolve(), 50);
            await gate.open.promise;
            calls.inFlight--;
            return {
              api: model.api, provider: model.provider, model: model.id,
              answers: { good: { value: true } } as unknown as ClassifierResult["answers"], usage: USAGE,
              stopReason: "stop", timestamp: 0,
            };
          },
        },
      },
      images: {
        "test-images": {
          generateImages: async (model): Promise<AssistantImages> => {
            calls.images++;
            return {
              api: model.api, provider: model.provider, model: model.id,
              output: [{ type: "image", data: PNG, mimeType: "image/png" }], stopReason: "stop", timestamp: 0,
            };
          },
        },
      },
    }),
  );
  setup.registry.install(createCodemodeExtension({ sandbox: new CodemodeSandbox() }));
  return { setup, calls, gate };
}

type Chat = ReturnType<typeof modelsChat>;
const HEADER = /^Script (completed|failed)\nWall time [\d.]+ seconds\nOutput:\n/;

async function tasksOf(harness: Harness) {
  return (await harness.commit((tx) => tx.scanTasks({ kind: ToolTask.definition.name }, 100), context)).items;
}

/** Pi's `run()`, observed. */
async function run(chat: Chat, code: string, env?: ExecutionEnv) {
  chat.setup.faux.setResponses([
    fauxAssistantMessage([fauxToolCall("codemode", { code }, { id: "s1" })], { stopReason: "toolUse" }),
    fauxAssistantMessage([fauxText("done")]),
  ]);
  const { harness, root } = await openChat(new MemoryStorage(), chat.setup, env === undefined ? {} : { env });
  // Each child's result as its settlement commit writes it to the caller's NestedCallDoc, which retires with the
  // caller: the usage the child's receipt carries, once per settlement.
  const settled: { taskId: number; usage: unknown; isError: unknown }[] = [];
  let committed = false;
  const unfollow = followCommits(harness, (publication) => {
    if (publication.kind !== "stored") return;
    // Every stored change: documents (the start, the journal, the children's results), tasks and entries.
    if (JSON.stringify(publication.changes).includes(PLANTED)) committed = true;
    for (const change of documentValues(publication)) {
      const result = (change.value as { result?: { taskId: number; usage?: unknown; isError?: unknown } }).result;
      if (change.record.kind === "pi.tool.nested-call" && result !== undefined) {
        settled.push({ taskId: result.taskId, usage: result.usage ?? null, isError: result.isError ?? null });
      }
    }
  });
  await (await root.submit({ type: "input", content: "go" }, context)).wait(context);
  unfollow();
  const entries = await allEntries(root);
  const entry = entries.find((candidate) => ToolResultEntry.is(candidate))!;
  const message = entry.model![0] as {
    content: { type: string; text?: string }[];
    details?: { calls: { id: number; name: string; status: string; error?: string }[] };
    isError?: boolean;
  };
  const text = message.content.map((item) => item.text ?? `<${item.type}>`).join("").replace(HEADER, "");
  const usage = await harness.snapshot(UsageDoc, root.id, context);
  const tasks = await tasksOf(harness);
  const children = [];
  for (const task of tasks) {
    const input = task.input as ToolTaskInput;
    if (input.kind !== "nested") continue;
    const results = settled.filter((each) => each.taskId === task.id);
    const outcome = task.state.status === "terminal" ? task.state.outcome.status : task.state.status;
    const model = (input.call.arguments as { model?: unknown }).model;
    children.push({
      key: input.key,
      tool: input.call.name,
      model: model === null || typeof model !== "object" ? model ?? null : model,
      outcome,
      // Every settlement of the child: one, or none for a child that never settled.
      settlements: results.map((each) => ({ isError: each.isError, usage: each.usage })),
    });
  }
  children.sort((a, b) => Number(a.key.slice(1)) - Number(b.key.slice(1)));
  const everything = JSON.stringify([message, entries, tasks, children]);
  await harness.close(context);
  // The returned value is the text without the note, when that is JSON (a long text spilled, a message or a shown
  // image's label is not, and is left out).
  const lines = text.split("\n");
  const note = lines.find((line) => line.startsWith("Note: ")) ?? null;
  let value: unknown = null;
  try {
    value = JSON.parse(lines.filter((line) => !line.startsWith("Note: ")).join("\n").trim());
  } catch {
    value = null;
  }
  return {
    value,
    note,
    spilled: text.includes("[Full output: "),
    imageBlocks: message.content.filter((item) => item.type === "image").length,
    isError: message.isError === true,
    rows: (message.details?.calls ?? []).map((row) => ({
      id: row.id, name: row.name, status: row.status, ...(row.error === undefined ? {} : { error: row.error }),
    })),
    requests: { classify: chat.calls.classify, images: chat.calls.images, maxInFlight: chat.calls.maxInFlight },
    children,
    spend: (usage as { tools?: Record<string, unknown> } | undefined)?.tools ?? {},
    leaked: committed || everything.includes(PLANTED),
  };
}

const cases: Record<string, unknown> = {};

// "reads the model catalog without credentials in headers"
cases["catalog"] = await run(
  modelsChat(),
  `const classifiers = await models.getModelsOfType("classifier", "test");
  const one = await models.getModelOfType("classifier", "test", "judge");
  const available = await models.getAvailableOfType("image");
  return [classifiers.map((m) => m.id), one.id, "headers" in one, available.map((m) => m.id)];`,
);

// "classifies through an internal tool: a nested call with its usage, hidden from tools and listings"
cases["hidden-classify"] = await run(
  modelsChat(),
  `const model = await models.getModelOfType("classifier", "test", "judge");
  const result = await models.classify(model, {
    state: { text: "hi" },
    questions: { good: { type: "bool", instructions: "Is it good?", criteria: { true: "yes", false: "no" } } },
  });
  const found = (await searchTools("classify generate images models")).length;
  const described = (await describeTool("pi.codemode.models.classify")) !== undefined;
  return [result.stopReason, result.answers.good.value, Object.keys(tools).some((name) => name.includes("models")), ALL_TOOLS.some((tool) => tool.name.includes("models")), found, described];`,
);

// "resolves a model call that failed with its result, as the coding agent does"
cases["declared-failure"] = await run(
  modelsChat(),
  `const model = await models.getModelOfType("classifier", "test", "judge");
  const result = await models.classify(model, {
    state: { fail: true },
    questions: { good: { type: "bool", instructions: "?", criteria: { true: "y", false: "n" } } },
  });
  return [result.stopReason, result.errorMessage];`,
);

// "rejects a bad classifier context with the expected shape, before any request" (the message in a list, so the
// captured value holds what the script caught)
cases["bad-context"] = await run(
  modelsChat(),
  `const model = await models.getModelOfType("classifier", "test", "judge");
  try { await models.classify(model, { prompt: "x" }); } catch (error) { return [error.message]; }`,
);

// "runs at most four model calls at once"
{
  const chat = modelsChat();
  chat.gate.open = deferred();
  chat.gate.atFour = true;
  cases["four-at-once"] = await run(
    chat,
    `const model = await models.getModelOfType("classifier", "test", "judge");
    const context = { state: {}, questions: { good: { type: "bool", instructions: "?", criteria: { true: "y", false: "n" } } } };
    return (await Promise.all(Array.from({ length: 8 }, () => models.classify(model, context)))).length;`,
  );
}

// "does not start a model call that waited for a slot after the script ended"
{
  const chat = modelsChat();
  chat.gate.open = deferred();
  const directory = await mkdtemp(join(tmpdir(), "pi-codemode-models-"));
  class SlowTempFiles extends NodeExecutionEnv {
    override async createTempDir(prefix: string | undefined, ctx: Context) {
      chat.gate.open.resolve();
      await new Promise((resolve) => setTimeout(resolve, 100));
      return super.createTempDir(prefix, ctx);
    }
  }
  try {
    cases["waiter-after-end"] = await run(
      chat,
      `const model = await models.getModelOfType("classifier", "test", "judge");
      const context = { state: {}, questions: { good: { type: "bool", instructions: "?", criteria: { true: "y", false: "n" } } } };
      for (let i = 0; i < 6; i++) models.classify(model, context).catch(() => {});
      await models.getModelsOfType("image");
      return "x".repeat(60000);`,
      new SlowTempFiles({ cwd: directory }),
    );
  } finally {
    await rm(directory, { recursive: true, force: true });
  }
}

// "notes generated images the script did not show"
cases["images-hidden"] = await run(
  modelsChat(),
  `const model = await models.getModelOfType("image", "test", "painter");
  const result = await models.generateImages(model, { input: [{ type: "text", text: "a cat" }] });
  return result.output.length;`,
);
cases["images-shown"] = await run(
  modelsChat(),
  `const model = await models.getModelOfType("image", "test", "painter");
  const result = await models.generateImages(model, { input: [{ type: "text", text: "a cat" }] });
  image(result.output[0]);`,
);

// codemode.test.ts "journals globals with their results and hands a replay the recorded ones", on SQLite closed while
// the script waits in `hold` and reopened with a replacement `next`: the replay answers the first call from the
// journal without any executor, the call after the catch-up runs the replacement.
async function restartTrace() {
  const directory = await mkdtemp(join(tmpdir(), "pi-codemode-models-restart-"));
  const path = join(directory, "session.sqlite");
  const counts = { first: 0, replacement: 0, holdRuns: 0 };
  const holds = { block: true, reached: deferred() };
  const code = "const n = await next(); await tools.hold({}); return [n, await next()];";
  const chat = (execute: () => Promise<number>): ChatSetup => {
    const setup = chatSetup();
    addTool(setup.registry, createCodemodeTool({
      sandbox: new CodemodeSandbox({ memoryLimitBytes: 64 * 1024 * 1024 }),
      globals: [{ name: "next", execute }],
    }));
    addTool(setup.registry, defineTool({
      name: "hold", description: "hold", parameters: obj({}), replay: "safe",
      execute: async (_args, _api, callContext) => {
        counts.holdRuns++;
        if (holds.block) {
          holds.reached.resolve();
          await aborted(callContext.abortSignal!);
        }
        return { output: [{ type: "text", text: "held" }] };
      },
    }));
    return setup;
  };
  try {
    const first = chat(async () => ++counts.first);
    first.faux.setResponses([
      fauxAssistantMessage([fauxToolCall("codemode", { code }, { id: "s1" })], { stopReason: "toolUse" }),
      fauxAssistantMessage([fauxText("done")]),
    ]);
    let opened = await openChat(await openNodeSqliteStorage(path), first);
    const id = (await opened.root.submit({ type: "input", content: "go" }, context)).id;
    await holds.reached.promise;
    const beforeRestart = { ...counts };
    await opened.harness.close(context);
    holds.block = false;
    const second = chat(async () => 100 + ++counts.replacement);
    second.faux.setResponses([fauxAssistantMessage([fauxText("done")])]);
    opened = await openChat((await openNodeSqliteStorage(path)) as Storage, second);
    opened.harness.resume();
    const status = (await (await opened.harness.submission(id, context))!.wait(context)).status;
    const entry = (await allEntries(opened.root)).find((candidate) => ToolResultEntry.is(candidate))!;
    const message = entry.model![0] as { content: { type: string; text?: string }[]; isError?: boolean };
    const text = message.content.map((item) => item.text ?? "").join("").replace(HEADER, "");
    await opened.harness.close(context);
    return {
      status,
      value: JSON.parse(text),
      isError: message.isError === true,
      beforeRestart: { first: beforeRestart.first, replacement: beforeRestart.replacement },
      executors: { first: counts.first, replacement: counts.replacement },
    };
  } finally {
    await rm(directory, { recursive: true, force: true });
  }
}

const trace = await restartTrace();
process.stdout.write(`${JSON.stringify({ cases, restart: trace }, null, 1)}\n`);
