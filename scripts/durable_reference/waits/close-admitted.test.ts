// Copy into packages/durable/test of the v1.5.0 runner snapshot.
import { writeFileSync } from "node:fs";
import { withAbortSignal } from "@earendil-works/chord/context";
import { defineTask } from "@earendil-works/pi-durable";
import { expect, it } from "vitest";
import type { Transaction } from "../src/session/transaction.ts";
import { ControlledStorage, context, flush, followCommits } from "./session-support.ts";
import { aborted, completed, deferred, openTasks, settled } from "./task-support.ts";

it("drains an admitted task commit through a cancelled close and held cleanup", async () => {
    const trace: unknown[] = [];
    const entered = deferred(), signalled = deferred(), cleanup = deferred();
    const active = defineTask<null, { phase: "run" }, null>({
        name: "close.active", version: 1, initial: () => ({phase: "run"}),
        phases: { run: async (_row, runtime) => {
            entered.resolve();
            try {
                await aborted(runtime.signal).catch(() => { trace.push("signalled"); signalled.resolve(); });
            } finally {
                await cleanup.promise;
                trace.push("callback-exited");
            }
        }},
        abort: async () => { throw new Error("unexpected abort handler"); },
    });
    const target = defineTask<null, { phase: "run" }, null>({
        name: "close.target", version: 1, initial: () => ({phase: "run"}),
        phases: { run: async () => { throw new Error("unregistered"); } }, abort: async () => {},
    });
    const storage = new ControlledStorage();
    const {harness} = await openTasks(storage, [active]);
    const root = await harness.root(context);
    const [running, id] = await root.commit(async tx => [
        await tx.createTask(active, null, {ownership: {kind: "conversation"}}),
        await tx.createTask(target, null, {ownership: {kind: "conversation"}}),
    ], context);
    const outcome = (wait: Promise<unknown>) => wait.then(() => "resolved", error => error.message);
    const outstanding = outcome(harness.waitForTask(id, context));
    await entered.promise;
    const watch = await harness.watchTaskGraph(context);
    const frames: unknown[] = [];
    watch.start(async frame => { frames.push(frame); });
    const publications: number[] = [];
    followCommits(harness, p => {
        if (p.kind === "stored" && p.changes.some(w => w.type === "task" && w.value.id === id)) {
            publications.push(p.seq);
            trace.push(["published", p.seq]);
        }
    });
    const held = storage.holdCommits();
    const write = root.commit(async tx => {
        const row = (await tx.task(id))!;
        (tx as unknown as Transaction).setTask({...row, state: completed(null)});
    }, context);
    await held.entered;
    trace.push("storage-entered");
    const queued = outcome(harness.waitForTask(id, context));
    const controller = new AbortController();
    const first = outcome(harness.close(withAbortSignal(controller.signal, context)));
    controller.abort(new Error("stop waiting"));
    expect(await first).toBe("stop waiting");
    const second = harness.close(context);
    const lateWrite = await outcome(harness.commit(() => {}, context));
    expect(lateWrite).toMatch(/closed/i);
    await signalled.promise;
    expect(await settled(second)).toBe(false);
    const firstWait = await outstanding;
    expect(firstWait).toMatch(/closed/i);
    held.release();
    await write;
    const queuedWait = await queued;
    expect(queuedWait).toMatch(/closed/i);
    expect(publications).toHaveLength(1);
    expect(await settled(second)).toBe(false);
    cleanup.resolve();
    await second;
    trace.push("second-close-returned");
    await flush();
    expect(frames).toEqual([]);
    expect(await watch.closed).toEqual({kind: "ended"});
    const reopened = await openTasks(storage.reopen(), [active]);
    const final = await reopened.harness.getTask(id, context);
    const oldRun = await reopened.harness.getTask(running, context);
    expect(final?.state).toEqual(completed(null));
    expect(oldRun?.state.status).toBe("pending");
    const marks = storage.commits.flat().filter(w => w.type === "task" && w.value.abortRequested);
    expect(marks).toEqual([]);
    const terminals = storage.commits.flat().filter(w =>
        w.type === "task" && w.value.id === id && w.value.state.status === "terminal");
    expect(terminals).toHaveLength(1);
    await reopened.harness.close(context);
    writeFileSync("pi-close-admitted.json", JSON.stringify({trace, firstWait, queuedWait, lateWrite, frames, final, oldRun, marks, terminals}, null, 2));
});
