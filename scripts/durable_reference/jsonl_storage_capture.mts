// Pi-derived MIT (c) 2025 Mario Zechner. See tests/fixtures/durable/UPSTREAM-LICENSE.txt.
// DE40e, phase storage-jsonl-v1: Pi durable 1.12.0's JsonlStorage over NodeExecutionEnv, case by case.
//
// Usage: node --import <snapshot>/packages/coding-agent/src/experimental/source-resolver.ts \
//          jsonl_storage_capture.mts <snapshot> <cases.json> <storage-jsonl-v1.native.json>
//
// <cases.json> is `python scripts/durable_reference/jsonl_storage_cases.py`: Pi test/jsonl-storage.test.ts's
// publication, recovery and batch cases as steps (the step language is in that file). Each case runs once in a fresh
// temporary directory ("cases"). Then, for every `open` step of a case that native ran over a non-empty directory
// (tests/fixtures/durable/storage-jsonl-v1.native.json), Pi opens native's directory as it was before that step and
// runs the steps up to the next `open` ("onNative"). The instrumented file system is Pi's InstrumentedEnv of
// jsonl-storage.test.ts (plus truncateFile, which recovery issues, and Pi's FailingJoin); every append, flush,
// truncate, write, rename and remove is recorded by file name, a flush of the storage directory as `flushDir:.`.
import { mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { basename, join } from "node:path";
import { pathToFileURL } from "node:url";

const [root, casesPath, nativePath] = process.argv.slice(2) as [string, string, string];
const load = (path: string) => import(pathToFileURL(join(root, path)).href);
const { JsonlStorage } = await load("packages/durable/src/storage/jsonl/index.ts");
const { NodeExecutionEnv } = await load("packages/durable/src/env/node.ts");
const { err, FileError } = await load("packages/durable/src/env/index.ts");
const { BACKGROUND_CONTEXT: context } = await load("packages/chord/src/context/index.ts");

type Json = null | boolean | number | string | Json[] | { [key: string]: Json };
type Step = { readonly do: string; readonly [key: string]: any };
type Failure = { readonly operation: string; readonly call?: number; readonly mode?: string };
type Files = Record<string, Json>;

function encodeBytes(bytes: Uint8Array): Json {
	try {
		// A leading byte order mark stays part of the snapshot.
		return new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(bytes);
	} catch {
		return { hex: Buffer.from(bytes).toString("hex") };
	}
}

function decodeBytes(value: Json): Uint8Array {
	if (typeof value === "string") return new TextEncoder().encode(value);
	return Buffer.from((value as { hex: string }).hex, "hex");
}

function snapshot(directory: string): Files {
	const files: Files = {};
	for (const name of readdirSync(directory).sort()) files[name] = encodeBytes(readFileSync(join(directory, name)));
	return files;
}

function materialize(directory: string, files: Files): void {
	for (const [name, content] of Object.entries(files)) writeFileSync(join(directory, name), decodeBytes(content));
}

class InstrumentedEnv extends NodeExecutionEnv {
	operations: string[] = [];
	private failure: Failure | undefined;
	private calls: Record<string, number> = {};

	fail(failure: Failure): void {
		this.failure = failure;
		this.clearLog();
	}

	clear(): void {
		this.failure = undefined;
		this.clearLog();
	}

	private clearLog(): void {
		this.calls = {};
		this.operations.length = 0;
	}

	private failing(operation: string, label: string): string | undefined {
		this.calls[operation] = (this.calls[operation] ?? 0) + 1;
		this.operations.push(`${operation}:${label}`);
		const failure = this.failure;
		if (failure?.operation !== operation || failure.call !== this.calls[operation]) return undefined;
		return failure.mode;
	}

	private async written(
		operation: string,
		path: string,
		content: string | Uint8Array,
		write: (data: string | Uint8Array) => Promise<any>,
	): Promise<any> {
		const mode = this.failing(operation, basename(path));
		if (mode === undefined) return write(content);
		if (mode === "before") return err(new FileError("unknown", `injected ${operation} failure`, path));
		const bytes = typeof content === "string" ? new TextEncoder().encode(content) : content;
		const data = mode === "short" ? bytes.subarray(0, Math.max(1, Math.floor(bytes.length / 2))) : content;
		const done = await write(data);
		if (!done.ok) return done;
		return err(new FileError("unknown", `injected ${operation} failure`, path));
	}

	private async plain(operation: string, label: string, path: string, run: () => Promise<any>): Promise<any> {
		const mode = this.failing(operation, label);
		if (mode === undefined) return run();
		if (mode === "after") {
			const done = await run();
			if (!done.ok) return done;
		}
		return err(new FileError("unknown", `injected ${operation} failure`, path));
	}

	override async joinPath(parts: string[], callContext: unknown): Promise<any> {
		if (this.failure?.operation === "join") return err(new FileError("unknown", "injected path resolution failure"));
		return super.joinPath(parts, callContext);
	}

	override appendFile(path: string, content: string | Uint8Array, callContext: unknown) {
		return this.written("append", path, content, (data) => super.appendFile(path, data, callContext));
	}

	override writeFile(path: string, content: string | Uint8Array, callContext: unknown) {
		return this.written("write", path, content, (data) => super.writeFile(path, data, callContext));
	}

	override flushFile(path: string, callContext: unknown) {
		return this.plain("flush", basename(path), path, () => super.flushFile(path, callContext));
	}

	override flushDir(path: string, callContext: unknown) {
		return this.plain("flushDir", ".", path, () => super.flushDir(path, callContext));
	}

	override truncateFile(path: string, size: number, callContext: unknown) {
		return this.plain("truncate", basename(path), path, () => super.truncateFile(path, size, callContext));
	}

	override renameFile(source: string, destination: string, callContext: unknown) {
		return this.plain("rename", `${basename(source)}->${basename(destination)}`, source, () =>
			super.renameFile(source, destination, callContext),
		);
	}

	override remove(path: string, options: unknown, callContext: unknown) {
		return this.plain("remove", basename(path), path, () => super.remove(path, options, callContext));
	}
}

function failure(error: unknown): Json {
	const value = error instanceof Error ? error : new Error(String(error));
	return { error: value.name, message: value.message };
}

// Pi's preparation-failure case commits a bigint, which no JSON carries.
function withInvalid(value: any): any {
	if (Array.isArray(value)) return value.map(withInvalid);
	if (value !== null && typeof value === "object") {
		if (value.$invalid === true) return 1n;
		return Object.fromEntries(Object.entries(value).map(([key, item]) => [key, withInvalid(item)]));
	}
	return value;
}

// A read value is kept as its JSON text: Pi reads integers beyond 2**53 - 1 (decision 3), which the repository's
// strict JSON loader refuses as numbers.
function text(value: unknown): Json {
	return value === undefined ? null : JSON.stringify(value);
}

async function readValue(storage: any, step: Step): Promise<unknown> {
	switch (step.read) {
		case "mint":
			return storage.mintId();
		case "conversation":
			return storage.conversation(step.id, context);
		case "entry":
			return storage.entry(step.id, context);
		case "task":
			return storage.task(step.id, context);
		case "submission":
			return storage.submission(step.id, context);
		case "document":
			return storage.document(step.id, step.at, context);
		case "findDocument":
			return storage.findDocument(step.address, step.at, context);
	}
	throw new Error(`unknown read ${step.read}`);
}

function edit(directory: string, step: Step): void {
	const path = join(directory, step.file);
	const data = step.hex === undefined ? undefined : Buffer.from(step.hex, "hex");
	switch (step.edit) {
		case "append":
			writeFileSync(path, data!, { flag: "a" });
			return;
		case "write":
			writeFileSync(path, data!);
			return;
		case "duplicate":
			writeFileSync(path, readFileSync(path), { flag: "a" });
			return;
		case "cut-last-line": {
			const bytes = readFileSync(path);
			const lines = bytes.toString("latin1").split("\n").filter((line) => line.length > 0);
			writeFileSync(path, bytes.subarray(0, bytes.length - Math.floor(lines.at(-1)!.length / 2)));
			return;
		}
		case "insert-unconfirmed": {
			const [first, second] = readFileSync(path, "utf8").trimEnd().split("\n");
			const unconfirmed = JSON.stringify({
				format: 1,
				type: "record",
				seq: 2,
				ordinal: 999,
				payload: { type: "document", id: 2, content: { kind: "delta", version: 1, ops: [] } },
			});
			writeFileSync(path, `${first}\n${unconfirmed}\n${second}\n`);
			return;
		}
		case "drop-value": {
			const record = JSON.parse(readFileSync(path, "utf8").trim());
			delete record.payload.content.value;
			writeFileSync(path, `${JSON.stringify(record)}\n`);
			return;
		}
	}
	throw new Error(`unknown edit ${step.edit}`);
}

async function run(directory: string, steps: readonly Step[]): Promise<Json[]> {
	const records: Json[] = [];
	let env: InstrumentedEnv | undefined;
	let storage: any;
	for (const step of steps) {
		const start = env?.operations.length ?? 0;
		const record: { [key: string]: Json } = {};
		switch (step.do) {
			case "open": {
				record.before = snapshot(directory);
				env = new InstrumentedEnv({ cwd: directory });
				if (step.fail !== undefined) env.fail(step.fail);
				try {
					storage = await JsonlStorage.open(directory, env, context, { fsync: step.fsync ?? false });
					record.outcome = "ok";
				} catch (error) {
					storage = undefined;
					record.outcome = failure(error);
				}
				record.ops = [...env.operations];
				records.push(record);
				continue;
			}
			case "fail":
				env!.fail(step.fail);
				break;
			case "clear":
				env!.clear();
				break;
			case "close":
				await storage?.close(context);
				storage = undefined;
				break;
			case "files":
				record.files = snapshot(directory);
				break;
			case "edit":
				edit(directory, step);
				break;
			case "commit": {
				if (storage === undefined) {
					record.outcome = "unopened";
					break;
				}
				const receipts: Json[] = [];
				try {
					const result = await storage.commit(
						withInvalid(step.batches),
						(index: number, seq: number) => receipts.push([index, seq]),
						context,
					);
					record.outcome = { stored: result.stored, refused: "refused" in result, receipts };
				} catch (error) {
					record.outcome = { ...(failure(error) as object), receipts };
				}
				break;
			}
			case "read":
				if (storage === undefined) {
					record.outcome = "unopened";
					break;
				}
				try {
					record.value = text(await readValue(storage, step));
				} catch (error) {
					record.outcome = failure(error);
				}
				break;
			default:
				throw new Error(`unknown step ${step.do}`);
		}
		const after = env?.operations ?? [];
		record.ops = step.do === "fail" || step.do === "clear" ? [] : after.slice(start);
		records.push(record);
	}
	await storage?.close(context);
	return records;
}

async function inDirectory<T>(use: (directory: string) => Promise<T>): Promise<T> {
	const directory = mkdtempSync(join(tmpdir(), "pi-durable-jsonl-"));
	try {
		return await use(directory);
	} finally {
		rmSync(directory, { recursive: true, force: true });
	}
}

/** The step ranges that begin with an `open` over a non-empty directory and end before the next `open`. */
function segments(steps: readonly Step[], records: readonly any[]): [number, number][] {
	const opens = steps.flatMap((step, index) => (step.do === "open" ? [index] : []));
	return opens
		.map((start, index): [number, number] => [start, opens[index + 1] ?? steps.length])
		.filter(([start]) => Object.keys(records[start].before).length > 0);
}

const cases = JSON.parse(readFileSync(casesPath, "utf8")) as Record<string, Step[]>;
const native = JSON.parse(readFileSync(nativePath, "utf8")) as { cases: Record<string, any[]> };
const captured: { [key: string]: Json } = {};
const onNative: { [key: string]: Json } = {};
for (const [name, steps] of Object.entries(cases)) {
	captured[name] = await inDirectory((directory) => run(directory, steps));
	const runs: { [key: string]: Json } = {};
	for (const [start, end] of segments(steps, native.cases[name]!)) {
		runs[String(start)] = await inDirectory(async (directory) => {
			materialize(directory, native.cases[name]![start].before);
			return run(directory, steps.slice(start, end));
		});
	}
	onNative[name] = runs;
}
process.stdout.write(
	`${JSON.stringify({ pin: "145f6b3a1f9239e82e587ad60a17290227ae1b55", node: process.version, cases: captured, onNative }, null, 1)}\n`,
);
