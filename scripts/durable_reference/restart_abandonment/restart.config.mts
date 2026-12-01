import { mergeConfig } from "vitest/config";
import upstream from "./vitest.config.ts";

export default mergeConfig(upstream, {
	resolve: { tsconfigPaths: true },
	test: { setupFiles: ["./restart-trace.mts"] },
});
