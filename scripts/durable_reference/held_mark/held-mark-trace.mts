// Retain the actual batches from the upstream held-mark test, in store order.
import { writeFileSync } from "node:fs";
import { MemoryStorage } from "@earendil-works/pi-durable";
import { afterEach, vi } from "vitest";

const commits = vi.spyOn(MemoryStorage.prototype, "commit");
afterEach(() => {
	writeFileSync("held-mark-batches.json", JSON.stringify(commits.mock.calls.map(([batches]) => batches)));
	commits.mockRestore();
});
