// Run in packages/durable/test in the literal release 1.5.0 snapshot.
import { writeFileSync } from "node:fs";
import { defineTask, type TaskId } from "@earendil-works/pi-durable";
import { expect, it } from "vitest";
import { ControlledStorage, context } from "./session-support.ts";
import { completed, openTasks } from "./task-support.ts";

it.each(["child", "mark"] as const)("queues %s first on the owner line", async (first) => {
    const normal: TaskId[] = [];
    const work = defineTask<null, { phase: "start" }, null>({
        name: "barrier.work", version: 1, initial: () => ({ phase: "start" }),
        phases: {start: async (row, runtime, ctx) => {
            normal.push(row.id);
            await runtime.commit(() => completed(null), ctx);
        }},
        abort: async (_row, runtime, ctx) => {
            await runtime.commit(() => ({status: "terminal", outcome: {status: "aborted"}}), ctx);
        },
    });
    const storage = new ControlledStorage();
    const { harness } = await openTasks(storage, [work]);
    const root = await harness.root(context);
    const owner = await root.commit(tx => tx.createTask(work, null, {ownership: {kind: "conversation"}}), context);
    const conversation = await root.commit(tx => tx.createConversation({ownership: {kind: "task", taskId: owner}}), context);
    const create = () => root.commit(tx => tx.createTask(work, null, {
        ownership: {kind: "conversation"}, conversationId: conversation.id,
    }), context);
    const mark = () => harness.abortTask(owner, context);
    const gate = storage.holdCommits();
    try {
        const ahead = first === "child" ? create() : mark();
        await gate.entered;
        const behind = first === "child" ? mark() : create();
        gate.release();
        const results = await Promise.all([ahead, behind]);
        const child = results[first === "child" ? 0 : 1] as TaskId;
        expect(results).toContain("marked");
        const markBatch = storage.commits.findIndex(batch => batch.some(w =>
            w.type === "task" && w.value.id === owner && w.value.abortRequested));
        const childBatch = storage.commits.findIndex(batch => batch.some(w =>
            w.type === "task" && w.value.id === child));
        expect(markBatch).toBeGreaterThanOrEqual(0);
        expect(childBatch).toBeGreaterThanOrEqual(0);
        expect(childBatch < markBatch).toBe(first === "child");
        const control = await root.commit(tx => tx.createTask(work, null, {ownership: {kind: "conversation"}}), context);
        const receipt = await harness.waitForTask(child, context);
        expect(receipt.state.outcome.status).toBe("aborted");
        await harness.waitForTask(control, context);
        expect(normal).toEqual([control]);
        writeFileSync(`pi-owner-${first}.json`, JSON.stringify({
            first, owner, child, control, normal, markBatch, childBatch, receipt, batches: storage.commits,
        }, null, 2));
    } finally {
        gate.release();
        await harness.close(context);
    }
});
