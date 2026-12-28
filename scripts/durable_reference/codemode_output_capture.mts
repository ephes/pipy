// Captures Pi durable 1.12.0's code mode result layout for tests/durable/test_codemode_output_comparison.py (DE37d).
// Pi-derived MIT (c) 2025 Mario Zechner. See tests/fixtures/durable/UPSTREAM-LICENSE.txt.
//
// Usage: node --import <resolver> codemode_output_capture.mts <pi checkout at 145f6b3a> <cases.json>
// Runs `formatResult` of `packages/durable/src/codemode/output.ts` over the cases of `codemode_output_cases.py`, each
// once with Pi's limits (4 MiB, 100 000 lines) and once with the native output bound (51 200 bytes, 2000 lines; DE37
// decision 9), with a recording writer: each attempted write's name, kind (text or bytes), SHA-256 and length (UTF-16
// units for text, bytes otherwise), in call order. Prints the content, `fullOutputPath` and the writes as JSON; the
// content of the run with Pi's limits as each block's SHA-256 and length (it only shows where the limits differ).
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

const [root, casesPath] = process.argv.slice(2) as [string, string];
const output = await import(pathToFileURL(join(root, "packages/durable/src/codemode/output.ts")).href);
const raw = readFileSync(casesPath);
type Writer = { dir?: string; fail?: Record<string, string>; missing?: true };
type Case = {
	id: string;
	result: unknown;
	generatedImages: number;
	wallMs: number;
	maxOutputTokens: number;
	calls: { name: string; status: string }[];
	write: Writer;
};
const cases = JSON.parse(raw.toString("utf8")) as Case[];

const LIMITS = {
	pi: { maxBytes: 4 * 1024 * 1024, maxLines: 100_000 },
	native: { maxBytes: 51_200, maxLines: 2000 },
};

function digest(data: string | Uint8Array) {
	const bytes = typeof data === "string" ? new TextEncoder().encode(data) : data;
	return {
		kind: typeof data === "string" ? "text" : "bytes",
		sha256: createHash("sha256").update(bytes).digest("hex"),
		length: data.length,
	};
}

/** A block as its digest: a text's SHA-256 (UTF-8) and length, an image's data SHA-256 and type. */
function block(item: { type: string; text?: string; data?: string; mimeType?: string }) {
	if (item.type !== "text") return { type: "image", sha256: digest(item.data!).sha256, mimeType: item.mimeType };
	const { sha256, length } = digest(item.text!);
	return { type: "text", sha256, length };
}

async function run(each: Case, limits: { maxBytes: number; maxLines: number }, digested: boolean) {
	const writes: unknown[] = [];
	const write = async (name: string, data: string | Uint8Array) => {
		const error = each.write.missing ? "no execution environment" : each.write.fail?.[name];
		writes.push({ name, ...digest(data), ok: error === undefined });
		return error === undefined
			? { kind: "saved" as const, path: `${each.write.dir}/${name}` }
			: { kind: "failed" as const, error };
	};
	const formatted = await output.formatResult(each.result, {
		generatedImages: each.generatedImages,
		wallMs: each.wallMs,
		maxOutputTokens: each.maxOutputTokens,
		calls: each.calls,
		limits,
		write,
	});
	const content = digested ? formatted.content.map(block) : formatted.content;
	return { content, fullOutputPath: formatted.fullOutputPath ?? null, writes };
}

const results: Record<string, Record<string, unknown>> = { pi: {}, native: {} };
for (const [name, limits] of Object.entries(LIMITS)) {
	for (const each of cases) results[name]![each.id] = await run(each, limits, name === "pi");
}
const captured = {
	reference: {
		commit: "145f6b3a1f9239e82e587ad60a17290227ae1b55",
		sources: ["packages/durable/src/codemode/output.ts"],
		node: process.version,
		capture: "scripts/durable_reference/codemode_output_capture.mts",
		cases: "scripts/durable_reference/codemode_output_cases.py",
		cases_sha256: createHash("sha256").update(raw).digest("hex"),
	},
	limits: LIMITS,
	results,
};
process.stdout.write(`${JSON.stringify(captured, null, 1)}\n`);
