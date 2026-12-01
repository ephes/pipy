// Installed beside the pinned durable tests in a temporary subdirectory.
// Run the upstream test of host death while a generation sleeps in a retry or
// waits for its tools, and observe Faux calls and the generation task records.
import { afterEach, vi } from "vitest";
import { appendFileSync } from "node:fs";
import "../harness-restart-failure.test.ts";

type Summary = { status: string; phase: string | null; restarts: number | null };
const setups: { faux: { state: { callCount: number } } }[] = [];
const opens: { callsBefore: number; first?: Summary; last?: Summary }[] = [];
let final: string | undefined;
const calls = () => setups.reduce((sum, setup) => sum + setup.faux.state.callCount, 0);

vi.mock(import("../chat-support.ts"), async (load) => {
  const original = await load();
  return {
    ...original,
    async openChat(...args: Parameters<typeof original.openChat>) {
      const setup = args[1];
      if (!setups.includes(setup)) setups.push(setup);
      const open: (typeof opens)[number] = { callsBefore: calls() };
      opens.push(open);
      const { harness, root } = await original.openChat(...args);
      const getTask = harness.getTask.bind(harness);
      vi.spyOn(harness, "getTask").mockImplementation(async (...taskArgs) => {
        const record = await getTask(...taskArgs);
        if (record !== undefined && record.kind === "pi.generation") {
          const state = record.state as { status: string; checkpoint?: { phase?: string } };
          const summary = { status: state.status, phase: state.checkpoint?.phase ?? null,
            restarts: record.restarts ?? null };
          open.first ??= summary;
          open.last = summary;
        }
        return record;
      });
      const submission = harness.submission.bind(harness);
      vi.spyOn(harness, "submission").mockImplementation(async (...submissionArgs) => {
        const handle = await submission(...submissionArgs);
        if (handle === undefined) return handle;
        const wait = handle.wait.bind(handle);
        return Object.assign(Object.create(Object.getPrototypeOf(handle)), handle, {
          wait: async (...waitArgs: Parameters<typeof handle.wait>) => {
            const settled = await wait(...waitArgs);
            final = settled.status;
            return settled;
          },
        });
      });
      return { harness, root };
    },
  };
});

afterEach(({ task }) => {
  const observed = {
    test: task.name,
    passed: task.result?.state === "pass",
    // Host death in open 0 (asleep in a retry) and open 1 (waiting for tools).
    opens: opens.map(({ callsBefore, first, last }, index) =>
      index === 0 ? { callsBefore, last } : { callsBefore, first, last }),
    callsAfter: calls(),
    final,
  };
  appendFileSync(process.env.PIPY_OBSERVATIONS!, JSON.stringify(observed) + "\n");
  setups.length = 0;
  opens.length = 0;
  final = undefined;
});
