// Installed beside the pinned durable tests in a temporary subdirectory.
// Run the upstream crash/close recipes and observe both actual Faux providers.
import { afterEach, vi } from "vitest";
import { appendFileSync } from "node:fs";
import { context } from "../session-support.ts";
import "../harness-restart-failure.test.ts";

const calls: (() => number)[] = [];
let end: { status: string; reason?: string } | undefined;

vi.mock(import("../chat-support.ts"), async (load) => {
  const original = await load();
  return {
    ...original,
    async openChat(...args: Parameters<typeof original.openChat>) {
      const setup = args[1];
      setup.settings.retry = { enabled: false };
      const { harness, root } = await original.openChat(...args);
      calls.push(() => setup.faux.state.callCount);
      if (calls.length === 2) {
        const lookup = vi.spyOn(harness, "submission");
        const close = harness.close.bind(harness);
        vi.spyOn(harness, "close").mockImplementation(async (...closeArgs) => {
          // The upstream test reconnects the original submission ID.
          const submission = await lookup.mock.results[0].value;
          const settled = await submission!.status(context);
          end = { status: settled.status };
          if (settled.status === "unanswered") end.reason = settled.reason;
          return close(...closeArgs);
        });
      }
      return { harness, root };
    },
  };
});

afterEach(({ task }) => {
  const observed = { test: task.name, calls: calls.map(count => count()), end };
  appendFileSync(process.env.PIPY_OBSERVATIONS!, JSON.stringify(observed) + "\n");
  calls.length = 0;
  end = undefined;
});
