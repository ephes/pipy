// Pipe jsonl_format_cases.py into this driver with the local pi-mono clone as argv[2].
// Read the pinned blob directly, irrespective of the reference checkout's working tree.
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { stripTypeScriptTypes } from "node:module";

const pin = "f9a26365568127461c47a07a37dcb42c140a3ac5";
if (process.version !== "v26.13.0") throw new Error("Expected Node v26.13.0");
const source = execFileSync("git", ["-C", process.argv[2], "show",
    pin + ":packages/durable/src/storage/jsonl/storage.ts"], { encoding: "utf8" });
// encodeCommit is pure. Drop the backend imports from the test-only module copy,
// and expose the actual method without instantiating the file or memory backend.
const driver = stripTypeScriptTypes(source).replace(/^import .*;$/gm, "")
    + "\nexport const encode = JsonlStorage.prototype.encodeCommit;";
const { encode } = await import("data:text/javascript;base64," + Buffer.from(driver).toString("base64"));
const cases = JSON.parse(readFileSync(0, "utf8"));
const lines = Object.fromEntries(Object.entries(cases).map(([name, writes], index) => {
    const { marker, sidecars } = encode(index + 1, writes);
    return [name, { marker, sidecars: Object.fromEntries(sidecars) }];
}));
process.stdout.write(JSON.stringify({ pin, lines }, null, 2) + "\n");
