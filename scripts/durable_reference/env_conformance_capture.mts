// Pi-derived MIT (c) 2025 Mario Zechner. See tests/fixtures/durable/UPSTREAM-LICENSE.txt.
// DE32b7, phase env-conformance-suite-v1: Pi durable 1.12.0's createEnvConformance on NodeExecutionEnv.
//
// Usage: node --import <snapshot>/packages/coding-agent/src/experimental/source-resolver.ts \
//          env_conformance_capture.mts <snapshot>
//
// The inventory is every case `createEnvConformance({ symlinks: true, listFiles: true })` declares, in Pi's order, with
// its timeout. The runs are the two registrations of test/env-node-conformance.test.ts on POSIX: a NodeExecutionEnv
// with the default watcher and one polling every 100 ms, each in a fresh temporary directory per case and with the
// default options (Pi's Node environment has no listFiles, so the listing cases are not registered for it). Each case
// runs once with Vitest's `expect` through Pi's `createExpectAssertions`, as the test file does; its outcome is
// "passed" or { failed: message }. tests/durable/test_env_conformance_comparison.py runs the native cases on both
// native adapters and compares them case by case (tests/fixtures/durable/env-conformance-suite-v1.expected.json).
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

const [root] = process.argv.slice(2) as [string];
const load = (path: string) => import(pathToFileURL(join(root, path)).href);
const { createEnvConformance } = await load("packages/durable/src/testing/env-conformance.ts");
const { createExpectAssertions } = await load("packages/durable/src/testing/assertions.ts");
const { NodeExecutionEnv } = await load("packages/durable/src/env/node.ts");
const { expect } = await load("node_modules/vitest/dist/index.js");

type Json = null | boolean | number | string | Json[] | { [key: string]: Json };

const assertions = createExpectAssertions(expect);

function inventory(): Json {
	const cases = createEnvConformance({
		assertions,
		withEnv: async () => {
			throw new Error("inventory only");
		},
		symlinks: true,
		listFiles: true,
	}) as { name: string; timeoutMs?: number }[];
	return cases.map((c) => ({ name: c.name, timeoutMs: c.timeoutMs ?? null }));
}

async function run(watch: Json | undefined): Promise<Json> {
	let lists: boolean | undefined;
	const withEnv = async (use: (env: unknown) => Promise<void>) => {
		const cwd = mkdtempSync(join(tmpdir(), "pi-durable-env-conformance-"));
		try {
			const env = new NodeExecutionEnv(watch === undefined ? { cwd } : { cwd, watch });
			lists = typeof env.listFiles === "function";
			await use(env);
		} finally {
			rmSync(cwd, { recursive: true, force: true });
		}
	};
	const cases = createEnvConformance({ assertions, withEnv }) as {
		name: string;
		run(): Promise<void>;
	}[];
	const outcomes: Json[] = [];
	for (const c of cases) {
		let outcome: Json = "passed";
		try {
			await c.run();
		} catch (error) {
			outcome = { failed: error instanceof Error ? error.message : String(error) };
		}
		outcomes.push({ name: c.name, outcome });
	}
	return { watch: watch ?? null, listFiles: lists ?? null, cases: outcomes };
}

const captured: Json = {
	inventory: inventory(),
	runs: {
		node: await run(undefined),
		"node-polling": await run({ mode: "polling", pollIntervalMs: 100 }),
	},
};
process.stdout.write(`${JSON.stringify(captured, null, 2)}\n`);
