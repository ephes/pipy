// Run from packages/durable in the reference runner's pinned source snapshot.
import { mergeConfig } from "vitest/config";
import upstream from "./vitest.config.ts";

export default mergeConfig(upstream, {
	resolve: { tsconfigPaths: true },
	test: { setupFiles: ["./held-mark-trace.mts"] },
});
