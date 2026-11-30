// Observe the pinned generation test's model calls and read each settled
// submission's own AssistantEntry from storage before the Harness closes.
import { appendFileSync } from "node:fs";
import { AssistantEntry } from "@earendil-works/pi-durable";
import { vi } from "vitest";
import { context } from "../session-support.ts";
import "../harness-generation.test.ts";

vi.mock(import("../chat-support.ts"), async (load) => {
  const original = await load();
  return {
    ...original,
    async openChat(...args: Parameters<typeof original.openChat>) {
      const setup = args[1];
      const stream = vi.spyOn(setup.models, "streamSimple");
      const { harness, root } = await original.openChat(...args);
      const submits = vi.spyOn(root, "submit");
      const close = harness.close.bind(harness);
      vi.spyOn(harness, "close").mockImplementation(async (...closeArgs) => {
        const answers = [];
        for (const [index, result] of submits.mock.results.entries()) {
          const settled = await (await result.value).status(context);
          if (settled.type !== "input" || settled.status !== "done") throw Error("Missing settled answer");
          const entry = await root.commit(tx => tx.entry(AssistantEntry, settled.answer), context);
          const message = entry?.model?.[0];
          if (message?.role !== "assistant") throw Error("Missing stored assistant message");
          const options = stream.mock.calls[index][2];
          answers.push({
            text: original.textOf(message),
            requested: options?.reasoning,
            stored: message.thinkingLevel,
          });
        }
        const observation = { answers, deferredFetches: setup.faux.state.deferredFetchCount };
        appendFileSync(process.env.PIPY_OBSERVATIONS!, JSON.stringify(observation) + "\n");
        return close(...closeArgs);
      });
      return { harness, root };
    },
  };
});
