// Run from the Pi 1.12.0 snapshot root. Pi-derived MIT (c) 2025 Mario Zechner.
// See tests/fixtures/durable/UPSTREAM-LICENSE.txt.
// P30/P18/P19 traces (DE29i): manual compaction through
// Conversation.compact() in the scenarios of Pi's harness-compaction tests
// (idle placement with instructions, nothing to compact, a retried
// summarization, a failed one and the summary after it, a second compaction
// over the first summary, an overflow compaction that retries the same
// attempt, a blocking and a background threshold compaction), each on MemoryStorage, on Node SQLite and on Node SQLite closed
// and reopened before every step.
// Every answer carries the fixed usage of the native fixture wire (20 input,
// 10 output; an error answer none), so the ledger counts answers, not faux
// prompt estimates. Entry and submission IDs are recorded as positions.
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { type AssistantMessage, fauxAssistantMessage, type Message } from "@earendil-works/pi-ai";
import {
  type CompactionPolicy, type Conversation, type Harness, LiveDoc, MemoryStorage, type Storage, UsageDoc,
} from "@earendil-works/pi-durable";
import { openNodeSqliteStorage } from "./packages/durable/src/storage/sqlite/node.ts";
import { allEntries, type ChatSetup, chatSetup, openChat, textOf, waitFor } from "./packages/durable/test/chat-support.ts";
import { context } from "./packages/durable/test/session-support.ts";

const USAGE = { input: 20, output: 10, cacheRead: 0, cacheWrite: 0, totalTokens: 30 };
const NONE = { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, totalTokens: 0 };
const COST = { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 };
const MANUAL: CompactionPolicy = { enabled: false, reserveTokens: 1000, keepRecentTokens: 150, backgroundTokens: 0 };
const ENABLED: CompactionPolicy = { ...MANUAL, enabled: true };
// Thresholds for the 128000-token window: blocking above 500 estimated tokens,
// and background above 500 below blocking at 2000.
const BLOCKING: CompactionPolicy = { ...ENABLED, reserveTokens: 127_500 };
const BACKGROUND: CompactionPolicy = { ...ENABLED, reserveTokens: 126_000, backgroundTokens: 1500 };
const OVERFLOW = "prompt is too long: 213462 tokens > 200000 maximum";

/** Pi `text`: about `tokens` estimated tokens, starting with `label`. */
const text = (label: string, tokens: number) => `${label} ${"x".repeat(Math.max(0, tokens * 4 - label.length - 1))}`;
const answer = (content: string) => fauxAssistantMessage(content);
const failure = (errorMessage: string) => fauxAssistantMessage("", { stopReason: "error", errorMessage });

type Answer = AssistantMessage | (() => Promise<AssistantMessage>);
type Faux = { agent: Answer[]; summaries: Answer[]; trace: Trace };
type Trace = {
  summaryRequests: { system: string; prompt: string }[];
  agentRequests: [string, string][][];
  outcomes: unknown[];
  live: unknown[];
  usage: unknown[];
};
type Chat = { harness: Harness; root: Conversation; setup: ChatSetup; faux: Faux };
type Open = () => Promise<Storage>;

/** Long filler runs as `<xN>`, so the capture stays readable. */
const short = (value: string) => value.replace(/x{10,}/g, (run) => `<x${run.length}>`);

function isSummary(messages: readonly Message[]): boolean {
  const first = messages[0];
  return first?.role === "system" && typeof first.content === "string"
    && first.content.startsWith("You are a context summarization assistant");
}

function texts(messages: readonly Message[]): [string, string][] {
  return messages.filter((m) => m.role !== "system").map((m) => [m.role, short(textOf(m) ?? "")]);
}

function setupFor(faux: Faux): ChatSetup {
  const setup = chatSetup({ models: [{ id: "faux-1", contextWindow: 128_000, maxTokens: 900 }] });
  setup.faux.setResponses(Array.from({ length: 200 }, () => async (transcript: any) => {
    const messages = [...transcript.messages] as Message[];
    if (isSummary(messages)) {
      faux.trace.summaryRequests.push({ system: messages[0]!.content as string, prompt: short(textOf(messages[1]) ?? "") });
      const step = faux.summaries.shift()!;
      return typeof step === "function" ? step() : step;
    }
    faux.trace.agentRequests.push(texts(messages));
    const step = faux.agent.shift()!;
    return typeof step === "function" ? step() : step;
  }));
  // The native fixture wire's usage: 20/10 per answer, none for an error.
  const stream = setup.models.streamSimple.bind(setup.models);
  setup.models.streamSimple = ((...args: Parameters<typeof stream>) => {
    const events = stream(...args);
    const result = events.result.bind(events);
    events.result = async () => {
      const message = await result();
      return { ...message, usage: { ...(message.stopReason === "error" ? NONE : USAGE), cost: COST } };
    };
    return events;
  }) as typeof stream;
  setup.settings.stream = { cacheRetention: "none" };
  setup.settings.compaction = MANUAL;
  setup.settings.retry = { enabled: true, maxRetries: 2, baseDelayMs: 1 };
  return setup;
}

async function openOn(storage: Storage, setup: ChatSetup, faux: Faux): Promise<Chat> {
  const { harness, root } = await openChat(storage, setup);
  harness.resume();
  return { harness, root, setup, faux };
}

function outcomeTree(outcome: any): unknown {
  if (outcome.status === "completed") return { status: "completed", result: Object.keys(outcome.result ?? {}).sort() };
  return { status: outcome.status, reason: outcome.error?.detail?.reason, message: outcome.error?.message };
}

function liveTree(value: any): unknown {
  const compactions = value?.compactions ?? {};
  return {
    compactions: Object.values(compactions).map((status: any) => status.trigger),
    ...(value?.compactionFailure === undefined ? {} : { compactionFailure: value.compactionFailure.error }),
  };
}

async function entriesTree(root: Conversation): Promise<unknown[]> {
  const all = await allEntries(root);
  const index = new Map(all.map((record, position) => [record.id, position]));
  return all.map((record: any) => ({
    kind: record.kind,
    ...(record.head === undefined ? {} : { head: index.get(record.head) }),
    ...(record.data?.reason === undefined ? {} : { reason: record.data.reason }),
    texts: (record.model ?? []).map((m: any) => [m.role, short(textOf(m) ?? ""), ...(m.stopReason === "error" ? ["error"] : [])]),
  }));
}

async function observe(chat: Chat): Promise<void> {
  const trace = chat.faux.trace;
  trace.live.push(liveTree(await chat.harness.snapshot(LiveDoc, chat.root.id, context)));
  const usage = (await chat.harness.snapshot(UsageDoc, chat.root.id, context))?.models ?? {};
  trace.usage.push(Object.values(usage).map((u: any) => [u.input, u.output, u.totalTokens]));
}

type Step = (chat: Chat) => Promise<void>;

const turn = (user: string, reply: string | AssistantMessage[]): Step => async (chat) => {
  chat.faux.agent.push(...(typeof reply === "string" ? [answer(reply)] : reply));
  const submission = await chat.root.submit({ type: "input", content: user }, context);
  if ((await submission.wait(context)).status !== "done") throw new Error("turn not done");
};
const history: Step[] = ["1", "2", "3"].map((n) => turn(text(`u${n}`, 100), text(`a${n}`, 100)));
const compact = (summaries: Answer[], instructions?: string): Step => async (chat) => {
  chat.faux.summaries.push(...summaries);
  const id = await chat.root.compact(instructions, context);
  const record = await chat.harness.waitForTask(id, context);
  chat.faux.trace.outcomes.push(outcomeTree(record.state.outcome));
};
const policy = (value: CompactionPolicy): Step => async (chat) => { chat.setup.settings.compaction = value; };

const SCENARIOS: Record<string, Step[]> = {
  manual: [...history, compact([answer("SUMMARY")], "focus on files"), turn("next", "done")],
  nothing: [turn("u1", "a1"), compact([])],
  retried: [...history, compact([failure("overloaded"), answer("SUMMARY")])],
  failed: [...history, compact([failure("bad request")]), compact([answer("SUMMARY")])],
  second: [
    ...history, compact([answer("FIRST")]),
    turn(text("u4", 100), text("a4", 100)), turn(text("u5", 100), text("a5", 100)),
    compact([answer("SECOND")]),
  ],
  overflow: [...history, policy(ENABLED), async (chat) => {
    chat.faux.summaries.push(answer("SUMMARY"));
    await turn(text("u4", 100), [failure(OVERFLOW), answer("fits")])(chat);
  }],
  blocking: [...history, policy(BLOCKING), async (chat) => {
    chat.faux.summaries.push(answer("SUMMARY"));
    await turn(text("u4", 600), "fits")(chat);
  }],
  background: [...history, policy(BACKGROUND), async (chat) => {
    // Pi summarizes beside the run; the native scheduler summarizes after
    // the run's request (DE29e decision 5). The summary waits for the run's
    // answer, so the placement is the one both give: idle, at once.
    let answered!: () => void;
    const done = new Promise<void>((resolve) => { answered = resolve; });
    chat.faux.summaries.push(async () => { await done; return answer("SUMMARY"); });
    await turn(text("u4", 600), "fits")(chat);
    answered();
    // Idle waits ignore a background compaction (Pi); wait for its end.
    await waitFor(async () =>
      Object.keys((await chat.harness.snapshot(LiveDoc, chat.root.id, context))?.compactions ?? {}).length === 0);
  }],
};

async function run(steps: Step[], open: Open, reopen: boolean): Promise<Trace> {
  const faux: Faux = {
    agent: [], summaries: [],
    trace: { summaryRequests: [], agentRequests: [], outcomes: [], live: [], usage: [] },
  };
  const setup = setupFor(faux);
  let chat = await openOn(await open(), setup, faux);
  for (const step of steps) {
    if (reopen) {
      await chat.harness.close(context);
      chat = await openOn(await open(), setup, faux);
    }
    await step(chat);
    await observe(chat);
  }
  const entries = await entriesTree(chat.root);
  await chat.harness.close(context);
  return { entries, ...faux.trace } as Trace;
}

const directory = await mkdtemp(join(tmpdir(), "pi-p30-"));
let n = 0;
const sqlite = (): Open => {
  const path = join(directory, `session-${n++}.sqlite`);
  return () => openNodeSqliteStorage(path);
};
const output: Record<string, unknown> = {};
try {
  for (const [name, steps] of Object.entries(SCENARIOS)) {
    const memory = await run(steps, async () => new MemoryStorage(), false);
    const file = await run(steps, sqlite(), false);
    const reopened = await run(steps, sqlite(), true);
    if (JSON.stringify(file) !== JSON.stringify(memory)) throw new Error(`${name}: SQLite differs from Memory`);
    if (JSON.stringify(reopened) !== JSON.stringify(memory)) throw new Error(`${name}: reopen differs from Memory`);
    output[name] = memory;
  }
} finally {
  await rm(directory, { recursive: true, force: true });
}
process.stdout.write(`${JSON.stringify(output, null, 2)}\n`);
