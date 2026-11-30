/** DE16i, adapted from the tool arm of Pi 1.5 harness-lifecycle.test.ts.
 * MIT (c) 2025 Mario Zechner. See tests/fixtures/durable/UPSTREAM-LICENSE.txt.
 * Run inside the pinned reference snapshot with its source resolver.
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import type { Context } from "@earendil-works/chord";
import { fauxAssistantMessage, fauxToolCall } from "@earendil-works/pi-ai";
import { defineTool, MemoryStorage, type TaskId } from "@earendil-works/pi-durable";
import { obj } from "@earendil-works/pi-schema";
import { chatSetup, openChat } from "./packages/durable/test/chat-support.ts";
import { addTool } from "./packages/durable/test/harness-support.ts";
import { context } from "./packages/durable/test/session-support.ts";
import { deferred, settled } from "./packages/durable/test/task-support.ts";

const [nativePath] = process.argv.slice(2);
assert.ok(nativePath, "pass the native close case’s bash-close.json");
const native = JSON.parse(readFileSync(nativePath, "utf8"));
assert.equal(native.stream_fault, false);
const setup = chatSetup();
const events: string[] = [];
const entered = deferred(), signalled = deferred(), release = deferred();
class ObservedStorage extends MemoryStorage {
    override async close(ctx: Context) {
        await super.close(ctx);
        events.push("storage-released");
    }
}
const storage = new ObservedStorage();
addTool(setup.registry, defineTool({
    name: "wait", description: "wait", parameters: obj({}),
    async execute(_args, _api, ctx) {
        ctx.abortSignal!.addEventListener("abort", () => {
            events.push("signal");
            signalled.resolve();
        }, { once: true });
        events.push("handler-enter");
        entered.resolve();
        await release.promise;
        events.push("handler-exit");
        return { output: [] };
    },
}));
setup.faux.setResponses([
    fauxAssistantMessage([fauxToolCall("wait", {}, { id: "c1" })], { stopReason: "toolUse" }),
]);
const { harness, root } = await openChat(storage, setup);
await root.submit({ type: "input", content: "go" }, context);
await entered.promise;
const closing = harness.close(context);
await signalled.promise;
assert.equal(await settled(closing), false);
await storage.task(1 as TaskId, context);
events.push("storage-held");
release.resolve();
await closing;
await assert.rejects(() => storage.task(1 as TaskId, context));
assert.deepEqual(events, ["handler-enter", "signal", "storage-held", "handler-exit", "storage-released"]);
console.log(JSON.stringify({ events, backend: "MemoryStorage" }));
assert.deepEqual(native.events, events, "native and Pi close order");
