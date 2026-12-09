// Capture the schema value from the release, including its shared event definitions.
// Usage: node telemetry_schema_capture.mts /path/to/pi-mono
import { execFileSync } from "node:child_process";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { registerHooks } from "node:module";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { pathToFileURL } from "node:url";

const pin = "f9a26365568127461c47a07a37dcb42c140a3ac5";
const source = process.argv[2];
if (!source || process.version !== "v26.13.0") {
    throw new Error("Expected Node v26.13.0 and a Pi checkout containing " + pin);
}
const snapshot = mkdtempSync(join(tmpdir(), "pipy-telemetry-schema-"));
try {
    const contract = "packages/telemetry/src/index.ts";
    const schema = "packages/durable/src/harness/telemetry.ts";
    for (const file of [schema, contract, ...["noop", "memory", "metrics"].map(
        name => `packages/telemetry/src/${name}.ts`
    )]) {
        const path = join(snapshot, file);
        mkdirSync(dirname(path), { recursive: true });
        writeFileSync(path, execFileSync("git", ["-C", source, "show", `${pin}:${file}`]));
    }
    registerHooks({
        resolve(specifier, context, next) {
            if (specifier === "@earendil-works/pi-telemetry")
                return { url: pathToFileURL(join(snapshot, contract)).href, shortCircuit: true };
            return next(specifier, context);
        },
    });
    const { DURABLE_TELEMETRY_SCHEMA } = await import(pathToFileURL(join(snapshot, schema)).href);
    console.log(JSON.stringify(DURABLE_TELEMETRY_SCHEMA, null, 2));
} finally {
    rmSync(snapshot, { recursive: true, force: true });
}
