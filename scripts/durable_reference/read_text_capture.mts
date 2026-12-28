// Captures Pi durable 1.12.0's `read` tool for tests/durable/test_coding_tools_read.py (DE33c).
//
// Usage: node --conditions=source read_text_capture.mts <pi checkout at 145f6b3a, dependencies resolvable>
// Runs `createReadTool()` of `packages/durable/src/tools/read.ts` on a `NodeExecutionEnv` over the cases of
// `test/tools-read-differential.test.ts` (the same seeded random files, offsets and limits) and prints, per call,
// the error message or the result: the shown text as its SHA-256 and UTF-8 size (the texts reach 50 KB each), whether
// the structured output is that text, the details and the diagnostics.
import { createHash } from "node:crypto";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

const [root] = process.argv.slice(2) as [string];
const durable = join(root, "packages/durable");
const load = (path: string) => import(pathToFileURL(join(durable, path)).href);
const { createReadTool } = await load("src/tools/read.ts");
const { NodeExecutionEnv } = await load("src/env/node.ts");
const { DEFAULT_MAX_BYTES } = await load("src/truncate.ts");
const { BACKGROUND_CONTEXT } = await import(pathToFileURL(join(root, "packages/chord/src/context/index.ts")).href);

// Copied from test/tools-read-differential.test.ts.
function random(seed: number): () => number {
	let state = seed >>> 0;
	return () => {
		state = (state + 0x6d2b79f5) >>> 0;
		let t = state;
		t = Math.imul(t ^ (t >>> 15), t | 1);
		t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
		return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
	};
}

const PIECES = [
	[0x0a],
	[0x0a],
	[0x61],
	[0x62, 0x63, 0x64, 0x65],
	[0xef, 0xbb, 0xbf],
	[0xc3, 0xa9],
	[0xe2, 0x82, 0xac],
	[0xf0, 0x9f, 0x98, 0x80],
	[0xe2, 0x82],
	[0xff],
	[0x0d, 0x0a],
];

function randomFile(next: () => number): Uint8Array {
	const kind = next();
	if (kind < 0.1) return Uint8Array.from([0xef, 0xbb, 0xbf, ...new TextEncoder().encode("x\n".repeat(2100))]);
	if (kind < 0.2) {
		const line = new Uint8Array(DEFAULT_MAX_BYTES + 200 + Math.floor(next() * 400)).fill(0x61);
		line[DEFAULT_MAX_BYTES - 1 + Math.floor(next() * 3)] = 0xc3;
		return Uint8Array.from([...line, 0x0a, 0x62]);
	}
	if (kind < 0.3) return new TextEncoder().encode(`${"0123456789".repeat(30)}\n`.repeat(200));
	const bytes: number[] = [];
	const pieces = Math.floor(next() * 80);
	for (let index = 0; index < pieces; index++) bytes.push(...PIECES[Math.floor(next() * PIECES.length)]!);
	return Uint8Array.from(bytes);
}

const OFFSETS = [undefined, 0, 1, 2, 3, 2.5, -4, 50, 2001, 3000, 1e20, Number.NaN];
const LIMITS = [undefined, 0, 1, 2, -3, -1e20, 1.5, 7, 2000, 2500, 1e20, Number.NaN];

const api = { output: () => {}, diagnostic: () => {}, details: async () => {}, agent: async () => ({}) };
const number = (value: number | undefined) =>
	value === undefined ? null : Number.isNaN(value) ? "NaN" : value;
const sha256 = (text: string) => createHash("sha256").update(text, "utf8").digest("hex");

const cwd = mkdtempSync(join(tmpdir(), "pi-durable-read-capture-"));
const cases: unknown[] = [];
try {
	const env = new NodeExecutionEnv({ cwd });
	const tool = createReadTool();
	for (let seed = 1; seed <= 400; seed++) {
		const next = random(seed);
		const file = randomFile(next);
		writeFileSync(join(cwd, "f.txt"), file);
		for (let trial = 0; trial < 4; trial++) {
			const offset = OFFSETS[Math.floor(next() * OFFSETS.length)];
			const limit = LIMITS[Math.floor(next() * LIMITS.length)];
			const args = {
				path: "f.txt",
				...(offset === undefined ? {} : { offset }),
				...(limit === undefined ? {} : { limit }),
			};
			const entry: Record<string, unknown> = { seed, offset: number(offset), limit: number(limit) };
			try {
				const result = await tool.execute(args, { ...api, env }, BACKGROUND_CONTEXT);
				const text = (result.output ?? []).map((part: { text: string }) => part.text).join("");
				entry.output = (result.output ?? []).map((part: { type: string }) => part.type);
				entry.text = { sha256: sha256(text), bytes: Buffer.byteLength(text, "utf8") };
				entry.structuredIsText = result.structuredOutput === text;
				entry.details = result.details ?? null;
				entry.diagnostics = result.diagnostics;
			} catch (error) {
				entry.error = (error as Error).message;
			}
			cases.push(entry);
		}
	}
} finally {
	rmSync(cwd, { recursive: true, force: true });
}
// One case per line.
const header = JSON.stringify({ pi: "durable 1.12.0 145f6b3a", source: "tools-read-differential.test.ts" });
process.stdout.write(`${header.slice(0, -1)},"cases":[\n${cases.map((c) => JSON.stringify(c)).join(",\n")}\n]}\n`);
