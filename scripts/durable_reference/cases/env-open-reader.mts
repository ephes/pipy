// Supplemental release 1.5 NodeExecutionEnv reader vector (see the evidence ledger).
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { BACKGROUND_CONTEXT as context } from "@earendil-works/chord/context";
import { getOrThrow, type BinaryReader } from "./packages/durable/src/env/index.ts";
import { NodeExecutionEnv } from "./packages/durable/src/env/node.ts";

const input = {
  originalHex: "7072650a610d0ac3a9ff0a6c617374",
  replacementHex: "780a7265706c61636564",
  offset: 4, length: 6, startLine: 1, endLine: 3,
};
async function observe(reader: BinaryReader) {
  const bytes = getOrThrow(await reader.read(input.offset, input.length, context));
  const scan = getOrThrow(await reader.scanLines({
    startLine: input.startLine, endLine: input.endLine,
  }, context));
  return { rangeHex: Buffer.from(bytes).toString("hex"), scan };
}

const cwd = await mkdtemp(join(tmpdir(), "open-reader-"));
const env = new NodeExecutionEnv({ cwd });
async function open() {
  return getOrThrow(await env.openBinaryReader("data", undefined, context));
}
try {
  getOrThrow(await env.writeFile("data", Buffer.from(input.originalHex, "hex"), context));
  const original = await open();
  try {
    getOrThrow(await env.renameFile("data", "moved", context));
    getOrThrow(await env.writeFile("data", Buffer.from(input.replacementHex, "hex"), context));
    const held = await observe(original);
    const replacement = await open();
    try {
      const reopened = await observe(replacement);
      console.log(JSON.stringify({ input, held, reopened }, null, 2));
    } finally {
      await replacement.close(context);
    }
  } finally {
    await original.close(context);
  }
} finally {
  try { await env.cleanup(context); }
  finally { await rm(cwd, { recursive: true, force: true }); }
}
