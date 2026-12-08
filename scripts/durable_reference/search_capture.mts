// Captures Pi durable 1.5.0's tool search ranking for tests/durable/test_durable_search.py (DE34a).
//
// Usage: node search_capture.mts <pi checkout at f9a26365> <cases.json>
// Runs `packages/durable/src/search.ts` (it imports nothing) over the cases of `search_cases.py` and prints the
// cases with the observed `tokenize` terms and `rankDocuments` names as JSON. `Intl.Segmenter` follows the ICU of the
// Node that runs it, so the output records the Node, ICU and Unicode versions.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

const [root, casesPath] = process.argv.slice(2) as [string, string];
const search = await import(pathToFileURL(join(root, "packages/durable/src/search.ts")).href);
const cases = JSON.parse(readFileSync(casesPath, "utf8")) as {
	tokenize: string[];
	rank: { query: string; documents: { name: string; text: string; namespaceText?: string }[]; limit: number }[];
};

const output = {
	reference: {
		commit: "f9a26365568127461c47a07a37dcb42c140a3ac5",
		sources: ["packages/durable/src/search.ts"],
		node: process.version,
		icu: process.versions.icu,
		unicode: process.versions.unicode,
		capture: "scripts/durable_reference/search_capture.mts",
	},
	tokenize: cases.tokenize.map((text) => ({ text, terms: search.tokenize(text) })),
	rank: cases.rank.map((each) => ({ ...each, names: search.rankDocuments(each.query, each.documents, each.limit) })),
};
process.stdout.write(`${JSON.stringify(output, null, 1)}\n`);
