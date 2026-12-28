// Vitest otherwise resolves unbuilt workspace packages through their dist exports.
// Delegate source aliases to the pin's preloaded Node resolver. Pi's default
// config leaves out files that mock modules, so this takes the part they share.
// No cache: the verified reference must keep exactly its own files.
import { fileURLToPath } from "node:url";
import { mergeConfig } from "vitest/config";
import { shared } from "../../vitest.config.ts";

export default mergeConfig(shared, {
  test: { cache: false },
  plugins: [{
    name: "pinned-workspace-sources",
    enforce: "pre",
    resolveId(id: string) {
      if (id.startsWith("@earendil-works/")) return fileURLToPath(import.meta.resolve(id));
    },
  }],
});
