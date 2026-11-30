// Copy into packages/durable/test of the v1.5.0 runner snapshot.
import { writeFileSync } from "node:fs";
import { withAbortSignal } from "@earendil-works/chord/context";
import { defineTask } from "@earendil-works/pi-durable";
import { expect, it } from "vitest";
import { ControlledStorage, context } from "./session-support.ts";
import { completed, deferred, openTasks, settled } from "./task-support.ts";

it.each(["task", "idle"] as const)("cancels a %s wait on a shared run", async (kind) => {
    const entered = deferred(), release = deferred();
    let runs = 0;
    const task = defineTask<null, { phase: "run" }, null>({
        name: "wait.shared", version: 1, initial: () => ({phase: "run"}),
        phases: { run: async (_row, runtime, ctx) => {
            runs++;
            entered.resolve();
            await release.promise;
            await runtime.commit(() => completed(null), ctx);
        }},
        abort: async () => { throw new Error("unexpected abort handler"); },
    });
    const storage = new ControlledStorage();
    const {harness} = await openTasks(storage, [task]);
    const root = await harness.root(context);
    const id = await root.commit(tx => tx.createTask(task, null, {ownership: {kind: "conversation"}}), context);
    const survivor = harness.waitForTask(id, context);
    await entered.promise;
    const controller = new AbortController();
    const ctx = withAbortSignal(controller.signal, context);
    const other = kind === "idle" ? root.waitForIdle(ctx) : harness.waitForTask(id, ctx);
    expect(await settled(other)).toBe(false);
    controller.abort(new Error("stop waiting"));
    const error = await other.then(() => "resolved", reason => reason.message);
    expect(error).toBe("stop waiting");
    expect(await settled(survivor)).toBe(false);
    release.resolve();
    const receipt = await survivor;
    await harness.close(context);
    const reopened = await openTasks(storage.reopen(), [task]);
    const stored = await reopened.harness.getTask(id, context);
    await reopened.harness.close(context);
    const marks = storage.commits.flat().filter(w => w.type === "task" && w.value.abortRequested);
    expect(runs).toBe(1);
    expect(marks).toEqual([]);
    expect(receipt.state).toEqual(completed(null));
    expect(stored).toEqual(receipt);
    writeFileSync(`pi-wait-${kind}.json`, JSON.stringify({error, runs, marks, receipt, stored}, null, 2));
});
