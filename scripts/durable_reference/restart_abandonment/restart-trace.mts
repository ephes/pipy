import { writeFileSync } from "node:fs";
import { MemoryStorage } from "@earendil-works/pi-durable";
import { afterEach, vi } from "vitest";
import { SqliteStorage } from "./src/storage/sqlite/storage.ts";

const memory = vi.spyOn(MemoryStorage.prototype, "commit");
const sqlite = vi.spyOn(SqliteStorage.prototype, "commit");

afterEach(({ task }) => {
	const name = task.name.replace(/[^a-z0-9]+/gi, "-");
	writeFileSync(`pi-restart-${name}.json`, JSON.stringify({
		test: task.name,
		memory: memory.mock.calls.map(([batches]) => batches),
		sqlite: sqlite.mock.calls.map(([batches]) => batches),
	}, null, 2));
	memory.mockClear();
	sqlite.mockClear();
});
