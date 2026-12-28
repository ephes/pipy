// Phase telemetry-v1 (DE39f): Pi durable's own Vitest configuration over the
// workspace's source aliases (vitest.base.ts, so no package needs a build),
// plus the recording setup file, with Vite's cache outside the snapshot.
// durable_telemetry_comparison.py copies it into packages/durable for the run.
import { fileURLToPath } from "node:url";
import { defineConfig, mergeConfig } from "vitest/config";
import workspace from "../../vitest.base.ts";
import base from "./vitest.config.ts";

export default mergeConfig(
	mergeConfig(workspace, base),
	defineConfig({
		// Pi 1.12.0's workspace configuration has no alias for this entry.
		resolve: {
			alias: [
				{
					find: /^@earendil-works\/pi-ai\/session-resources$/,
					replacement: fileURLToPath(new URL("../ai/src/session-resources.ts", import.meta.url)),
				},
			],
		},
		cacheDir: process.env.PIPY_TELEMETRY_CACHE,
		test: { setupFiles: ["./test/pipy-telemetry-setup.ts"] },
	}),
);
