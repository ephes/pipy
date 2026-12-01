// Retain the actual storage calls in the literal structured-wait cases.
import { writeFileSync } from "node:fs";
import { MemoryStorage } from "@earendil-works/pi-durable";
import { afterEach, beforeEach, vi } from "vitest";
import { SqliteStorage } from "./src/storage/sqlite/storage.ts";

beforeEach(() => {
	vi.spyOn(MemoryStorage.prototype, "commit");
	vi.spyOn(SqliteStorage.prototype, "commit");
});
afterEach(({ task }) => {
	const name = task.name.replace(/[^a-z0-9]+/gi, "-");
	writeFileSync(`pi-fail-fast-${name}.json`, JSON.stringify({
		test: task.name,
		memory: vi.mocked(MemoryStorage.prototype.commit).mock.calls.map(([batches]) => batches),
		sqlite: vi.mocked(SqliteStorage.prototype.commit).mock.calls.map(([batches]) => batches),
	}, null, 2));
	vi.restoreAllMocks();
});
