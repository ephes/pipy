// Observe the pinned cases without replacing storage or changing their barriers.
import { writeFileSync } from "node:fs";
import { MemoryStorage } from "@earendil-works/pi-durable";
import { afterEach, beforeEach, vi } from "vitest";

beforeEach(() => {
	vi.spyOn(MemoryStorage.prototype, "commit");
});
afterEach(({ task }) => {
	const name = task.name.replace(/[^a-z0-9]+/gi, "-");
	const calls = vi.mocked(MemoryStorage.prototype.commit).mock.calls;
	writeFileSync(`pi-cascade-${name}.json`, JSON.stringify({
		test: task.name,
		batches: calls.map(([batches]) => batches),
	}, null, 2));
	vi.restoreAllMocks();
});
