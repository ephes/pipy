// Call the actual Harness-wrapped Models from a durable task. The spy delegates
// to the real Models method and Faux provider; persist only synthetic options.
import { appendFileSync } from "node:fs";
import { expect, it, vi } from "vitest";
import { fauxAssistantMessage, type ClientIdentity } from "@earendil-works/pi-ai";
import { defineExtension, defineTask, MemoryStorage } from "@earendil-works/pi-durable";
import { chatSetup, openChat } from "../chat-support.ts";
import { context } from "../session-support.ts";

it("forwards model identity and keeps the Models receiver", async () => {
  const host: ClientIdentity = {
    attribution: { name: "fixture-host", url: "https://host.invalid", categories: ["fixture"] },
  };
  for (const name of ["default", "host", "request-null"]) {
    const setup = chatSetup();
    setup.identity = name === "default" ? undefined : host;
    setup.faux.setResponses([fauxAssistantMessage("ok")]);
    const calls = vi.spyOn(setup.models, "streamSimple");
    const probe = defineTask({
      name: "fixture.identity",
      version: 1,
      initial: () => ({ phase: "send" as const }),
      phases: {
        send: async (_task, runtime, ctx) => {
          const options = {
            sessionId: "identity-fixture",
            ...(name === "request-null" ? { identity: { attribution: null } } : {}),
          };
          const stream = runtime.models.streamSimple(setup.faux.getModel(), { messages: [] }, options);
          const message = await stream.result();
          await runtime.commit(() => ({
            status: "terminal", outcome: { status: "completed", result: message.stopReason },
          }), ctx);
        },
      },
      abort: async () => { throw Error("Unexpected abort"); },
    });
    setup.registry.install(defineExtension({ name: "fixture", tasks: [probe] }));
    const { harness, root } = await openChat(new MemoryStorage(), setup);
    try {
      const id = await harness.commit(tx => tx.createTask(probe, {}, {
        ownership: { kind: "conversation" }, conversationId: root.id,
      }), context);
      harness.resume();
      const settled = await harness.waitForTask(id, context);
      expect(settled.state.outcome).toEqual({ status: "completed", result: "stop" });
      expect(setup.faux.state.callCount).toBe(1);
      expect(calls).toHaveBeenCalledTimes(1);
      const options = calls.mock.calls[0][2];
      // This caller supplies only these options. Exclude all authentication material.
      expect(Object.keys(options!).sort()).toEqual(["identity", "sessionId"]);
      const observation = {
        case: name,
        receiver: calls.mock.contexts[0] === setup.models,
        options: { sessionId: options?.sessionId, identity: options?.identity },
      };
      appendFileSync(process.env.PIPY_OBSERVATIONS!, JSON.stringify(observation) + "\n");
    } finally {
      await harness.close(context);
    }
  }
});
