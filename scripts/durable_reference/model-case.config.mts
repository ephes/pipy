// Vitest otherwise resolves unbuilt workspace packages through their dist exports.
// Delegate source aliases to the pin's preloaded Node resolver.
import { fileURLToPath } from "node:url";
import { mergeConfig } from "vitest/config";
import upstream from "../../vitest.config.ts";

export default mergeConfig(upstream, {
  plugins: [{
    name: "pinned-workspace-sources",
    enforce: "pre",
    resolveId(id: string) {
      if (id.startsWith("@earendil-works/")) return fileURLToPath(import.meta.resolve(id));
    },
  }],
});
