// Captures Pi 1.12.0's tool argument validation for tests/durable/test_de45c_tool_arguments.py (DE45c-R3, U49).
//
// Usage: node pi_schema_arguments_capture.mts <pi checkout at 145f6b3a> <cases.json>
// Runs pi-ai's `validateToolArguments` (packages/ai/src/utils/validation.ts, which the durable Harness's `validate`
// calls) and the durable Harness's `structuredOutputError` (packages/durable/src/harness/tool.ts) over the cases,
// compiled by pi-schema from packages/schema/src. Neither function is reachable without the workspace's package
// links, so their source is cut out of the files, its types stripped, and `compile` and `formats` are passed in.
// Prints the cases with the observed values as JSON.
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { stripTypeScriptTypes } from "node:module";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

const [root, casesPath] = process.argv.slice(2) as [string, string];
const schemaSource = join(root, "packages/schema/src");
const { compile } = await import(pathToFileURL(join(schemaSource, "index.ts")).href);
const { formats } = await import(pathToFileURL(join(schemaSource, "formats/index.ts")).href);

function cut(file: string, start: string): string {
	const source = readFileSync(join(root, file), "utf8");
	const at = source.indexOf(start);
	const end = source.indexOf("\n}\n", at);
	if (at < 0 || end < 0) throw new Error(`no ${start} in ${file}`);
	return source.slice(at, end + 2);
}

const validation = "packages/ai/src/utils/validation.ts";
const validateToolArguments = new Function(
	"compile",
	"formats",
	`${stripTypeScriptTypes(
		[
			"const validatorCache = new WeakMap();",
			cut(validation, "function getValidator("),
			cut(validation, "function formatValidationPath("),
			cut(validation, "export function validateToolArguments(").replace("export ", ""),
		].join("\n"),
	)}\nreturn validateToolArguments;`,
)(compile, formats) as (tool: unknown, call: unknown) => unknown;

const harnessTool = "packages/durable/src/harness/tool.ts";
const structuredOutputError = new Function(
	"compile",
	"formats",
	`${stripTypeScriptTypes(
		["const structuredValidators = new WeakMap();", cut(harnessTool, "function structuredOutputError(")].join("\n"),
	)}\nreturn structuredOutputError;`,
)(compile, formats) as (tool: unknown, result: unknown) => string | undefined;

interface Case {
	name: string;
	kind: "arguments" | "structured";
	tool: string;
	schema: object;
	value: unknown;
}

const cases = JSON.parse(readFileSync(casesPath, "utf8")) as Case[];
const observed = cases.map((c) => {
	if (c.kind === "structured") {
		const error = structuredOutputError(
			{ name: c.tool, structuredOutputSchema: c.schema },
			{ output: [], structuredOutput: c.value },
		);
		return { ...c, expected: error === undefined ? { ok: true } : { error } };
	}
	try {
		const value = validateToolArguments(
			{ name: c.tool, description: c.tool, parameters: c.schema },
			{ type: "toolCall", id: "call", name: c.tool, arguments: c.value },
		);
		return { ...c, expected: { ok: true, value } };
	} catch (error) {
		return { ...c, expected: { error: (error as Error).message } };
	}
});

const digest = (file: string) => createHash("sha256").update(readFileSync(join(root, file))).digest("hex");
const sources = [
	validation,
	harnessTool,
	...["coerce.ts", "compiler.ts", "explain.ts", "validator.ts", "checks.ts", "resolver.ts"].map(
		(name) => `packages/schema/src/${name}`,
	),
];
process.stdout.write(
	`${JSON.stringify(
		{
			pin: "145f6b3a1f9239e82e587ad60a17290227ae1b55",
			node: process.version,
			sources: Object.fromEntries(sources.map((file) => [file, digest(file)])),
			cases: observed,
		},
		null,
		1,
	)}\n`,
);
