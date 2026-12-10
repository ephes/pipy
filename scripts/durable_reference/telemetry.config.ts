// Phase telemetry-v1 (DE39f): Pi durable's own Vitest configuration over the
// workspace's source aliases (vitest.base.ts, so no package needs a build),
// plus the recording setup file, with Vite's cache outside the snapshot.
// durable_telemetry_comparison.py copies it into packages/durable for the run.
import { defineConfig, mergeConfig } from "vitest/config";
import workspace from "../../vitest.base.ts";
import base from "./vitest.config.ts";

export default mergeConfig(
	mergeConfig(workspace, base),
	defineConfig({
		cacheDir: process.env.PIPY_TELEMETRY_CACHE,
		test: { setupFiles: ["./test/pipy-telemetry-setup.ts"] },
	}),
);
