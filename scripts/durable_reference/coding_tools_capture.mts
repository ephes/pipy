// Pi-derived MIT (c) 2025 Mario Zechner. See tests/fixtures/durable/UPSTREAM-LICENSE.txt.
// DE33g, phase coding-tools-v1: Pi durable 1.12.0's coding tools over the cases of coding_tools_cases.py.
//
// Usage: node --import <snapshot>/packages/coding-agent/src/experimental/source-resolver.ts \
//          coding_tools_capture.mts <snapshot> <cases.json>
//
// Every call runs `tool.execute` of `createCodingTools()` (or `createCodingTools({ images })` with the Photon
// processor, `createPowerShellTool()` for powershell, whose fake environment starts only the case's `programs`) over Pi's `fakeApi` of tools.test.ts (the
// environment, collected output with what the environment skipped, the retained output, reported diagnostics, the
// agent's model through `api.models`) and an in-memory environment: files under `/work`, a fixed mtime, scripted
// `exec` runs. A thrown error is recorded as `{ thrown: message }` (what `harness/tool.ts` makes of it: an error
// result with a `tool_error` diagnostic). Text over 4096 UTF-8 bytes and image data are recorded by SHA-256 and size.
// tests/durable/test_coding_tools_comparison.py runs pipy's tools over the same cases and a Python environment with
// the same rules and compares (tests/fixtures/durable/coding-tools-v1.expected.json).
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

const [root, casesPath] = process.argv.slice(2) as [string, string];
const load = (path: string) => import(pathToFileURL(join(root, path)).href);
const tools = await load("packages/durable/src/tools/index.ts");
const envModule = await load("packages/durable/src/env/index.ts");
const imageModule = await load("packages/durable/src/tools/image.ts");
const photon = await load("packages/durable/src/images/index.ts");
const chordContext = await load("packages/chord/src/context/index.ts");
const { ok, err, FileError, ExecutionError, LineScanner } = envModule;
const context = chordContext.BACKGROUND_CONTEXT;

const wasm = readFileSync(
	createRequire(join(root, "packages/durable/package.json")).resolve("@silvia-odwyer/photon/photon_rs_bg.wasm"),
);
const processor = photon.createPhotonImages(wasm);

type Json = null | boolean | number | string | Json[] | { [key: string]: Json };
type Run = {
	chunks?: { text: string; stream: "stdout" | "stderr"; skipped?: Json }[];
	exitCode?: number;
	spillPath?: string;
	error?: { code: string; message: string; spillPath?: string };
};
type Case = {
	name: string;
	tool: string;
	args: Json;
	files: Record<string, string>;
	prepare?: boolean;
	images?: boolean;
	env?: boolean;
	model?: { input: string[] };
	window?: Json;
	runs?: Run[];
	programs?: string[];
};
const cases = JSON.parse(readFileSync(casesPath, "utf8")) as { cwd: string; cases: Case[] };

const MTIME = 1767225600000;
const encoder = new TextEncoder();
const sha = (bytes: Uint8Array) => createHash("sha256").update(bytes).digest("hex");

/** Text as recorded: itself up to 4096 UTF-8 bytes, else its SHA-256 and size. */
function text(value: string): Json {
	const bytes = encoder.encode(value);
	return bytes.length <= 4096 ? value : { sha256: sha(bytes), bytes: bytes.length };
}

function image(data: string, mimeType: string): Json {
	const bytes = Uint8Array.from(Buffer.from(data, "base64"));
	const size = imageModule.imageDimensions(bytes, mimeType);
	return {
		type: "image",
		mimeType,
		sha256: sha(bytes),
		bytes: bytes.length,
		dimensions: size === undefined ? null : [size.width, size.height],
	};
}

function normalize(path: string): string {
	const parts: string[] = [];
	for (const part of path.split("/")) {
		if (part === "" || part === ".") continue;
		if (part === "..") parts.pop();
		else parts.push(part);
	}
	return `/${parts.join("/")}`;
}

const basename = (path: string) => path.slice(path.lastIndexOf("/") + 1);

/** The in-memory environment: regular files under their absolute paths, directories implied by them. */
class FakeEnv {
	readonly id = "fake";
	readonly cwd: string;
	readonly files = new Map<string, Uint8Array>();
	readonly exec_calls: Json[] = [];
	readonly runs: Run[];
	readonly programs: string[] | undefined;

	constructor(cwd: string, files: Record<string, string>, runs: Run[] = [], programs?: string[]) {
		this.cwd = cwd;
		for (const [path, data] of Object.entries(files)) this.files.set(path, Uint8Array.from(Buffer.from(data, "base64")));
		this.runs = [...runs];
		this.programs = programs;
	}

	#abs(path: string): string {
		return normalize(path.startsWith("/") ? path : `${this.cwd}/${path}`);
	}

	#isDir(path: string): boolean {
		if (path === "/") return true;
		for (const name of this.files.keys()) if (name.startsWith(`${path}/`)) return true;
		return false;
	}

	#info(path: string): { name: string; path: string; kind: string; size: number; mtimeMs: number } | undefined {
		const data = this.files.get(path);
		if (data !== undefined) return { name: basename(path), path, kind: "file", size: data.length, mtimeMs: MTIME };
		if (this.#isDir(path)) return { name: basename(path), path, kind: "directory", size: 0, mtimeMs: MTIME };
		return undefined;
	}

	async absolutePath(path: string) {
		return ok(this.#abs(path));
	}

	async joinPath(parts: string[]) {
		return ok(normalize(parts.join("/")));
	}

	async fileInfo(path: string) {
		const abs = this.#abs(path);
		const info = this.#info(abs);
		return info === undefined
			? err(new FileError("not_found", `ENOENT: no such file or directory, lstat '${abs}'`, abs))
			: ok(info);
	}

	async exists(path: string) {
		return ok(this.#info(this.#abs(path)) !== undefined);
	}

	async canonicalPath(path: string) {
		const abs = this.#abs(path);
		return this.#info(abs) === undefined
			? err(new FileError("not_found", `ENOENT: no such file or directory, realpath '${abs}'`, abs))
			: ok(abs);
	}

	async readTextFile(path: string) {
		const abs = this.#abs(path);
		const data = this.files.get(abs);
		if (data !== undefined) return ok(new TextDecoder("utf-8", { ignoreBOM: true }).decode(data));
		if (this.#isDir(abs)) return err(new FileError("is_directory", "EISDIR: illegal operation on a directory, read", abs));
		return err(new FileError("not_found", `ENOENT: no such file or directory, open '${abs}'`, abs));
	}

	async writeFile(path: string, content: string | Uint8Array) {
		const abs = this.#abs(path);
		if (this.#isDir(abs)) {
			return err(new FileError("is_directory", `EISDIR: illegal operation on a directory, open '${abs}'`, abs));
		}
		this.files.set(abs, typeof content === "string" ? encoder.encode(content) : content);
		return ok(undefined);
	}

	async openBinaryReader(path: string) {
		const abs = this.#abs(path);
		const data = this.files.get(abs);
		if (data === undefined) {
			if (this.#isDir(abs)) {
				return err(new FileError("is_directory", "EISDIR: illegal operation on a directory, read", abs));
			}
			return err(new FileError("not_found", `ENOENT: no such file or directory, open '${abs}'`, abs));
		}
		const info = { name: basename(abs), path: abs, kind: "file", size: data.length, mtimeMs: MTIME };
		return ok({
			info: async () => ok(info),
			read: async (offset: number, length: number) => ok(data.slice(offset, offset + length)),
			scanLines: async (options: { startLine: number; endLine?: number }) => {
				const scanner = new LineScanner(options.startLine, options.endLine);
				scanner.push(data);
				return ok(scanner.finish());
			},
			close: async () => {},
		});
	}

	async exec(
		command: string | readonly string[],
		options: {
			cwd?: string;
			env?: Record<string, string>;
			inheritEnv?: boolean;
			timeout?: number;
			onOutput?: (text: string, context: unknown, info: { stream: string; skipped?: Json }) => void;
			spill?: Json;
			window?: Json;
		},
	) {
		this.exec_calls.push({
			command: typeof command === "string" ? command : [...command],
			cwd: options.cwd ?? null,
			env: options.env ?? null,
			inheritEnv: options.inheritEnv ?? null,
			timeout: options.timeout ?? null,
			spill: options.spill ?? null,
			window: options.window ?? null,
		});
		if (typeof command !== "string" && this.programs !== undefined && !this.programs.includes(command[0]!)) {
			return err(new ExecutionError("spawn_error", `spawn ${command[0]} ENOENT`));
		}
		const run = this.runs.shift();
		if (run === undefined) return err(new ExecutionError("unknown", "no scripted run"));
		for (const chunk of run.chunks ?? []) {
			options.onOutput?.(chunk.text, context, {
				stream: chunk.stream,
				...(chunk.skipped === undefined ? {} : { skipped: chunk.skipped }),
			});
		}
		if (run.error !== undefined) {
			const error = new ExecutionError(run.error.code, run.error.message);
			if (run.error.spillPath !== undefined) error.spillPath = run.error.spillPath;
			return err(error);
		}
		return ok({ exitCode: run.exitCode ?? 0, ...(run.spillPath === undefined ? {} : { spillPath: run.spillPath }) });
	}

	snapshot(): Json {
		const files: { [key: string]: Json } = {};
		for (const [path, data] of [...this.files.entries()].sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0))) {
			files[path] = { sha256: sha(data), bytes: data.length };
		}
		return files;
	}
}

type Diagnostic = { severity: string; code?: string; message: string };
const diagnostic = (each: Diagnostic): Json => [each.severity, each.code ?? null, each.message];

function structured(value: unknown): Json {
	if (value === undefined) return null;
	if (typeof value === "string") return text(value);
	const object = value as Record<string, Json>;
	if (object.type === "image") return image(object.data as string, object.mimeType as string);
	if (typeof object.output === "string") return { ...object, output: text(object.output) };
	return object;
}

function output(items: { type: string; text?: string; data?: string; mimeType?: string }[] | undefined): Json {
	if (items === undefined) return null;
	return items.map((item) => (item.type === "text" ? text(item.text!) : image(item.data!, item.mimeType!)));
}

/** One tool of the extension (or `createPowerShellTool`), as `createCodingTools` declares it. */
function declaration(tool: Record<string, unknown>): Json {
	return {
		name: tool.name as string,
		description: tool.description as string,
		parameters: tool.parameters as Json,
		structuredOutputSchema: (tool.structuredOutputSchema as Json) ?? null,
		outputLimits: (tool.outputLimits as Json) ?? null,
		replay: (tool.replay as string) ?? "unsafe",
		callers: (tool.callers as Json) ?? null,
		deferred: (tool.deferred as boolean) ?? false,
		prepareArguments: typeof tool.prepareArguments === "function",
	};
}

function toolFor(each: Case): Record<string, any> {
	if (each.tool === "powershell") return tools.createPowerShellTool();
	const extension = tools.createCodingTools(each.images ? { images: processor } : {});
	return extension.tools.find((tool: { name: string }) => tool.name === each.tool);
}

async function observe(each: Case): Promise<Json> {
	const env = new FakeEnv(cases.cwd, each.files, each.runs, each.tool === "powershell" ? each.programs : undefined);
	const streamed: Json[] = [];
	const reported: Json[] = [];
	const api = {
		taskId: 1,
		conversationId: 1,
		callId: "call",
		env: each.env === false ? undefined : env,
		outputWindow: each.window ?? undefined,
		output: (chunk: string, skipped?: Json) => streamed.push([chunk, skipped ?? null]),
		retainedOutput: () => ({ text: streamed.map((entry) => (entry as [string])[0]).join(""), truncated: false }),
		diagnostic: (each_: Diagnostic) => reported.push(diagnostic(each_)),
		details: async () => {},
		agent: async () => (each.model === undefined ? {} : { model: { provider: "fake", modelId: "model" } }),
		models: { getModel: () => (each.model === undefined ? undefined : { id: "model", input: each.model.input }) },
	};
	const tool = toolFor(each);
	const args = each.prepare && tool.prepareArguments !== undefined ? tool.prepareArguments(each.args) : each.args;
	let result: Json;
	try {
		const value = await tool.execute(args, api, context);
		result = {
			output: output(value.output),
			isError: value.isError ?? false,
			details: value.details ?? null,
			structured: structured(value.structuredOutput),
			diagnostics: (value.diagnostics ?? []).map(diagnostic),
		};
	} catch (error) {
		result = { thrown: (error as Error).message };
	}
	return {
		result,
		reported,
		streamed: streamed.map(([chunk, skipped]) => [text(chunk as string), skipped]),
		exec: env.exec_calls,
		files: env.snapshot(),
	};
}

const observed: { [key: string]: Json } = {};
for (const each of cases.cases) observed[each.name] = await observe(each);

const extension = tools.createCodingTools();
const withImages = tools.createCodingTools({ images: processor });
const capture = {
	reference: {
		commit: "145f6b3a1f9239e82e587ad60a17290227ae1b55",
		node: process.version,
		capture: "scripts/durable_reference/coding_tools_capture.mts",
	},
	extension: {
		name: extension.name,
		tools: extension.tools.map(declaration),
		withImages: withImages.tools.map(declaration),
		powershell: declaration(tools.createPowerShellTool()),
	},
	cases: observed,
};
process.stdout.write(`${JSON.stringify(capture, null, 1)}\n`);
