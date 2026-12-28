// Captures Pi durable 1.12.0's edit core for tests/durable/test_coding_tools_edit.py (DE33b).
//
// Usage: node edit_core_capture.mts <pi checkout at 145f6b3a, `diff` 8.0.4 resolvable> <cases.json>
// Runs `packages/durable/src/tools/edit-diff.ts` as `edit.ts` does (and `generateUnifiedPatch` directly) and
// `prepareEditArguments` of `edit.ts` (not exported, so its two functions are cut out of the source, their types
// stripped), and prints the observed values as JSON.
import { readFileSync } from "node:fs";
import { stripTypeScriptTypes } from "node:module";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

const [root, casesPath] = process.argv.slice(2) as [string, string];
const tools = join(root, "packages/durable/src/tools");
const core = await import(pathToFileURL(join(tools, "edit-diff.ts")).href);
const diffPackage = JSON.parse(readFileSync(join(root, "node_modules/diff/package.json"), "utf8"));
if (diffPackage.version !== "8.0.4") throw new Error(`diff ${diffPackage.version}, expected 8.0.4`);

const source = readFileSync(join(tools, "edit.ts"), "utf8");
function cut(name: string): string {
	const start = source.indexOf(`function ${name}(`);
	const end = source.indexOf("\n}\n", start);
	if (start < 0 || end < 0) throw new Error(`no ${name} in edit.ts`);
	return source.slice(start, end + 2);
}
const prepareEditArguments = new Function(
	`${stripTypeScriptTypes(`${cut("isSingleEditInput")}\n${cut("prepareEditArguments")}`)}\nreturn prepareEditArguments;`,
)() as (input: unknown) => unknown;

interface Case {
	name: string;
	raw: string;
	path: string;
	edits: { oldText: string; newText: string }[];
}

// edit.ts `execute` between `readTextFile` and `writeFile`.
function edit(c: Case): unknown {
	try {
		const { bom, text: content } = core.stripBom(c.raw);
		const originalEnding = core.detectLineEnding(content);
		const { baseContent, newContent } = core.applyEditsToNormalizedContent(
			core.normalizeToLF(content),
			c.edits,
			c.path,
		);
		const diffResult = core.generateDiffString(baseContent, newContent);
		return {
			content: bom + core.restoreLineEndings(newContent, originalEnding),
			text: `Successfully replaced ${c.edits.length} block(s) in ${c.path}.`,
			details: {
				diff: diffResult.diff,
				patch: core.generateUnifiedPatch(c.path, baseContent, newContent),
				...(diffResult.firstChangedLine === undefined ? {} : { firstChangedLine: diffResult.firstChangedLine }),
			},
		};
	} catch (error) {
		return { error: (error as Error).message };
	}
}

const input = JSON.parse(readFileSync(casesPath, "utf8")) as {
	edits: Case[];
	prepare: unknown[];
	patches: { path: string; old: string; new: string; context?: number }[];
};
process.stdout.write(
	JSON.stringify(
		{
			edits: input.edits.map((c) => ({ ...c, expected: edit(c) })),
			prepare: input.prepare.map((value) => {
				const copy = structuredClone(value);
				const prepared = prepareEditArguments(value);
				if (JSON.stringify(value) !== JSON.stringify(copy)) throw new Error("prepareEditArguments mutated");
				return { input: value, expected: prepared };
			}),
			patches: input.patches.map((p) => ({
				...p,
				expected: core.generateUnifiedPatch(p.path, p.old, p.new, ...(p.context === undefined ? [] : [p.context])),
			})),
		},
		null,
		1,
	),
);
process.stdout.write("\n");
