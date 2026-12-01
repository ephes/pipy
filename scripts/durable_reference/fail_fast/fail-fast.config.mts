import { mergeConfig } from "vitest/config";
import upstream from "./vitest.config.ts";

export default mergeConfig(upstream, {
	resolve: { tsconfigPaths: true },
	test: { setupFiles: ["./fail-fast-trace.mts"] },
});
