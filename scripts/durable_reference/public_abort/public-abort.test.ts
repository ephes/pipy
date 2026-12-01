// Install in packages/durable/test in the pinned Pi snapshot.
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { defineTask, MemoryStorage, type TaskId } from "@earendil-works/pi-durable";
import { expect, it } from "vitest";
import { openNodeSqliteStorage } from "../src/storage/sqlite/node.ts";
import { context } from "./session-support.ts";
import { aborted, completed, deferred, openTasks, settled } from "./task-support.ts";

const rootOwner = { ownership: { kind: "conversation" } } as const;

it("joins an explicitly selected background run and shares its cleanup", async () => {
	const entered = deferred(),
		finalizing = deferred(),
		releaseRun = deferred();
	const cleaning = deferred(),
		releaseAbort = deferred();
	const events: string[] = [];
	const task = defineTask<null, { phase: "run" }, null>({
		name: "public.join",
		version: 1,
		initial: () => ({ phase: "run" }),
		phases: {
			run: async (_row, runtime) => {
				entered.resolve();
				try {
					await aborted(runtime.signal);
				} finally {
					finalizing.resolve();
					await releaseRun.promise;
					events.push("run exited");
				}
			},
		},
		abort: async (_row, runtime, ctx) => {
			events.push("abort entered");
			cleaning.resolve();
			await releaseAbort.promise;
			expect(runtime.signal.aborted).toBe(false);
			await runtime.commit(() => ({ status: "terminal", outcome: { status: "aborted" } }), ctx);
		},
	});
	const { harness } = await openTasks(new MemoryStorage(), [task]);
	const root = await harness.root(context);
	const id = await root.commit((tx) => tx.createTask(task, null, { ...rootOwner, background: true }), context);
	await expect(harness.abortTask(999999 as TaskId, context)).rejects.toThrow("does not exist");
	harness.resume();
	await entered.promise;
	const first = harness.abortTask(id, context);
	await finalizing.promise;
	const marked = await harness.getTask(id, context);
	expect(marked?.abortRequested).toBe(true);
	expect(await settled(first)).toBe(false);
	const second = harness.abortTask(id, context);
	releaseRun.resolve();
	expect(await Promise.all([first, second])).toEqual(["marked", "marked"]);
	await cleaning.promise;
	expect(await harness.abortTask(id, context)).toBe("marked");
	const held = await harness.getTask(id, context);
	expect(held?.state.status).toBe("running");
	releaseAbort.resolve();
	const terminal = await harness.waitForTask(id, context);
	expect(await harness.abortTask(id, context)).toBe("terminal");
	expect(events).toEqual(["run exited", "abort entered"]);
	await writeFile("pi-public-join.json", JSON.stringify({ marked, held, terminal, events }, null, 2));
	await harness.close(context);
});

it("checks direct ownership and waits for one child cleanup", async () => {
	const entered = deferred(),
		finish = deferred();
	const events: string[] = [];
	let child: TaskId, foreign: TaskId;
	const childTask = defineTask<null, { phase: "run" }, null>({
		name: "public.child",
		version: 1,
		initial: () => ({ phase: "run" }),
		phases: {
			run: async (_row, runtime) => {
				await aborted(runtime.signal);
			},
		},
		abort: async (_row, runtime, ctx) => {
			events.push("child cleanup");
			entered.resolve();
			await finish.promise;
			await runtime.commit(() => ({ status: "terminal", outcome: { status: "aborted" } }), ctx);
		},
	});
	const parentTask = defineTask<null, { phase: "run" }, null>({
		name: "public.owner",
		version: 1,
		initial: () => ({ phase: "run" }),
		phases: {
			run: async (_row, runtime, ctx) => {
				await expect(runtime.abortOwned(foreign, ctx)).rejects.toThrow("not owned");
				await Promise.all([runtime.abortOwned(child, ctx), runtime.abortOwned(child, ctx)]);
				expect((await runtime.getTask(child, ctx))?.state.status).toBe("terminal");
				await runtime.abortOwned(child, ctx);
				events.push("owner continued");
				await runtime.commit(() => completed(null), ctx);
			},
		},
		abort: async () => {},
	});
	const { harness } = await openTasks(new MemoryStorage(), [childTask, parentTask]);
	const root = await harness.root(context);
	const parent = await root.commit(async (tx) => {
		const id = await tx.createTask(parentTask, null, rootOwner);
		child = await tx.createTask(childTask, null, { ownership: { kind: "task", taskId: id } });
		foreign = await tx.createTask(childTask, null, rootOwner);
		return id;
	}, context);
	harness.resume();
	await entered.promise;
	expect(events).toEqual(["child cleanup"]);
	finish.resolve();
	const terminal = await harness.waitForTask(parent, context);
	expect(terminal.state.outcome.status).toBe("completed");
	expect(events).toEqual(["child cleanup", "owner continued"]);
	await writeFile(
		"pi-public-owned.json",
		JSON.stringify({ events, parent: terminal, child: await harness.getTask(child!, context) }, null, 2),
	);
	await harness.close(context);
});

it.each(["missing_task", "task_too_old", "no_migrate", "migration_failed", "migrated"])(
	"reopens and resolves %s",
	async (reason) => {
		const dir = await mkdtemp(join(tmpdir(), "pi-public-abort-"));
		try {
			const path = join(dir, "session.sqlite");
			const original = defineTask<null, { phase: "run" }, null>({
				name: "public.blocked",
				version: 2,
				initial: () => ({ phase: "run" }),
				phases: { run: async () => {} },
				abort: async () => {},
			});
			const first = await openTasks(await openNodeSqliteStorage(path), [original]);
			const root = await first.harness.root(context);
			const id = await root.commit((tx) => tx.createTask(original, null, rootOwner), context);
			await first.harness.close(context);
			const current = defineTask({
				...original.definition,
				version: reason === "task_too_old" ? 1 : 3,
				abort: async (_row, runtime, ctx) => {
					await runtime.commit(() => ({ status: "terminal", outcome: { status: "aborted" } }), ctx);
				},
				...(reason === "migrated" ? { migrate: (input, checkpoint) => ({ input, checkpoint }) } : {}),
				...(reason === "migration_failed"
					? {
							migrate: () => {
								throw new Error("cannot migrate");
							},
						}
					: {}),
			});
			const { harness } = await openTasks(
				await openNodeSqliteStorage(path),
				reason === "missing_task" ? [] : [current],
			);
			expect(await harness.abortTask(id, context)).toBe("marked");
			const marked = await harness.getTask(id, context);
			if (reason === "migrated") {
				expect(marked).toMatchObject({ version: 2, abortRequested: true, state: { status: "pending" } });
			} else {
				expect(marked?.state).toEqual({
					status: "terminal",
					outcome: { status: "orphaned", reason: reason === "no_migrate" ? "migration_failed" : reason },
				});
			}
			await harness.close(context);
			const last = await openTasks(await openNodeSqliteStorage(path), [reason === "migrated" ? current : original]);
			expect(await last.harness.getTask(id, context)).toEqual(marked);
			const terminal = await last.harness.waitForTask(id, context);
			if (reason === "migrated") {
				expect(terminal).toMatchObject({ version: 3, state: { outcome: { status: "aborted" } } });
			}
			expect(await last.harness.abortTask(id, context)).toBe("terminal");
			await writeFile(`pi-public-${reason}.json`, JSON.stringify({ marked, terminal }, null, 2));
			await last.harness.close(context);
		} finally {
			await rm(dir, { recursive: true, force: true });
		}
	},
);

it("joins a restart-marked direct child after its foreground cleanup", async () => {
	const dir = await mkdtemp(join(tmpdir(), "pi-owned-restart-"));
	const release = deferred(),
		cleaning = deferred(),
		joining = deferred();
	let child: TaskId, leaf: TaskId;
	const events: (TaskId | string)[] = [];
	const work = defineTask<null, { phase: "run" }, null>({
		name: "restart.child",
		version: 1,
		initial: () => ({ phase: "run" }),
		phases: {
			run: async () => {
				throw new Error("abandoned normal phase ran");
			},
		},
		abort: async (row, runtime, ctx) => {
			expect(row.abortReason).toBe("restart");
			events.push(row.id);
			if (row.id === leaf) {
				cleaning.resolve();
				await release.promise;
			}
			await runtime.commit(() => ({ status: "terminal", outcome: { status: "aborted" } }), ctx);
		},
	});
	const owner = defineTask<null, { phase: "run" }, null>({
		name: "restart.owner",
		version: 1,
		initial: () => ({ phase: "run" }),
		phases: {
			run: async (_row, runtime, ctx) => {
				const wait = runtime.abortOwned(child, ctx);
				joining.resolve();
				await wait;
				expect(await runtime.getTask(child, ctx)).toMatchObject({
					abortReason: "restart",
					state: { status: "terminal", outcome: { status: "aborted" } },
				});
				events.push("owner continued");
				await runtime.commit(() => completed(null), ctx);
			},
		},
		abort: async () => {},
	});
	const path = join(dir, "session.sqlite");
	try {
		const first = await openTasks(await openNodeSqliteStorage(path), [owner, work]);
		const root = await first.harness.root(context);
		const parent = await root.commit(async (tx) => {
			const id = await tx.createTask(owner, null, rootOwner);
			child = await tx.createTask(work, null, { ownership: { kind: "task", taskId: id }, abandonOnRestart: true });
			leaf = await tx.createTask(work, null, { ownership: { kind: "task", taskId: child } });
			return id;
		}, context);
		await first.harness.close(context);
		const { harness } = await openTasks(await openNodeSqliteStorage(path), [owner, work]);
		try {
			harness.resume();
			await Promise.all([joining.promise, cleaning.promise]);
			expect(events).toEqual([leaf!]);
			release.resolve();
			const terminal = await harness.waitForTask(parent, context);
			expect(terminal.state.outcome.status).toBe("completed");
			expect(events).toEqual([leaf!, child!, "owner continued"]);
			const records = await Promise.all([parent, child!, leaf!].map((id) => harness.getTask(id, context)));
			await writeFile("pi-public-owned-restart.json", JSON.stringify(records, null, 2));
		} finally {
			release.resolve();
			await harness.close(context);
		}
	} finally {
		await rm(dir, { recursive: true, force: true });
	}
});
