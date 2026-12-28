// Run from the Pi 1.12.0 snapshot root. Pi-derived MIT (c) 2025 Mario Zechner.
// See tests/fixtures/durable/UPSTREAM-LICENSE.txt.
// Deferred commits (session-deferred-commits.test.ts) on Node SQLite with a manual clock and manual timers, across
// a crash (a failed Session) and clean closes: what holds a change, what stores it, and what a reopen finds.
import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import {
	type CommitOptions,
	type CommitPublication,
	type ConversationId,
	createSession,
	defineDoc,
	type Session,
	type SetTimer,
} from "@earendil-works/pi-durable";
import type { SessionImpl } from "./packages/durable/src/session/session.ts";
import { openNodeSqliteStorage } from "./packages/durable/src/storage/sqlite/node.ts";
import { context } from "./packages/durable/test/session-support.ts";

type Text = { text: string };
/** A latest, initial-fork conversation document, the kind a deferred commit may hold. */
const TextDoc = defineDoc<Text>({
	kind: "test.deferred.text", version: 1, scope: "conversation", history: "latest", fork: "initial",
	initial: () => ({ text: "" }), checkpointWhen: () => false,
});
const DEFERRED: CommitOptions = { persistence: { kind: "deferred" } };
const within = (withinMs: number): CommitOptions => ({ persistence: { kind: "deferred", withinMs } });

type Armed = { callback: () => void; delayMs: number; disarmed: boolean; fired: boolean };

/** A sorted, ID-free label per change of one publication: table write type, or document kind and text. */
function labels(publication: CommitPublication): string[] {
	return publication.changes.map(change => change.type === "document"
		? `${change.kind}:${(change as { value?: Text }).value?.text ?? ""}`
		: change.type).sort();
}

async function open(path: string, now: { at: number }) {
	const storage = await openNodeSqliteStorage(path);
	const timers: Armed[] = [];
	const setTimer: SetTimer = (callback, delayMs, { background }) => {
		if (background) return undefined;
		const timer: Armed = { callback, delayMs, disarmed: false, fired: false };
		timers.push(timer);
		return () => { timer.disarmed = true; };
	};
	const session = createSession(storage, { now: () => now.at, setTimer });
	const published: string[][] = [];
	session.observeCommits({ advance: publication => { published.push(labels(publication)); }, end: () => {} });
	return {
		storage, session, published,
		armed: () => timers.filter(timer => !timer.disarmed && !timer.fired).map(timer => timer.delayMs),
		async fire() {
			for (const timer of timers) {
				if (timer.disarmed || timer.fired) continue;
				timer.fired = true;
				timer.callback();
			}
			await (session as SessionImpl).readOnLine(async () => {});
		},
		held: () => (session as SessionImpl).documentCacheSizes.held,
	};
}

type Host = Awaited<ReturnType<typeof open>>;

async function append(session: Session, id: ConversationId, text: string, options: CommitOptions = DEFERRED) {
	await session.commit(async tx => { (await tx.doc(TextDoc, id)).text += text; }, context, options);
}

/** The text Storage has for each conversation's document, read past the Session. */
async function stored(storage: Host["storage"], ids: Record<string, ConversationId>) {
	const texts: Record<string, string | null> = {};
	for (const [name, id] of Object.entries(ids)) {
		const address = { kind: TextDoc.definition.kind, scope: { kind: "conversation", conversationId: id } } as const;
		const record = await storage.findDocument(address, "current", context);
		const value = record === undefined ? undefined : await storage.document(record.id, "current", context);
		texts[name] = (value?.value as Text | undefined)?.text ?? null;
	}
	return texts;
}

async function memory(session: Session, ids: Record<string, ConversationId>) {
	const texts: Record<string, string> = {};
	for (const [name, id] of Object.entries(ids)) texts[name] = (await session.snapshot(TextDoc, id, context)).text;
	return texts;
}

async function observe(host: Host, ids: Record<string, ConversationId>, from: number) {
	return { memory: await memory(host.session, ids), stored: await stored(host.storage, ids),
		held: host.held(), armed: host.armed(), published: host.published.slice(from) };
}

const directory = await mkdtemp(join(tmpdir(), "pipy-deferred-progress-"));
try {
	const path = join(directory, "store.sqlite");
	const now = { at: 1000 };
	const result: Record<string, unknown> = {};
	let host = await open(path, now);
	const ids = {
		a: await host.session.commit(async tx => (await tx.createConversation({ ownership: { kind: "ownerless" } })).id, context),
		b: await host.session.commit(async tx => (await tx.createConversation({ ownership: { kind: "ownerless" } })).id, context),
	};
	for (const id of Object.values(ids)) await host.session.commit(async tx => { await tx.doc(TextDoc, id); }, context);

	// Two deferred appends: adopted in memory, nothing stored or published, one timer at the default 1,000 ms.
	let from = host.published.length;
	await append(host.session, ids.a, "a");
	await append(host.session, ids.a, "b");
	result.held = await observe(host, ids, from);

	// An entry that does not read the document and a write-free read store nothing.
	from = host.published.length;
	await host.session.commit(async tx => { await tx.appendEntry(ids.a, { kind: "test.other" }); }, context);
	await host.session.commit(async tx => { await tx.doc(TextDoc, ids.a); }, context);
	result.unrelated = await observe(host, ids, from);

	// A writing commit that reads the document stores the held change with what it derived.
	from = host.published.length;
	await host.session.commit(async tx => {
		const text = (await tx.doc(TextDoc, ids.a)).text;
		await tx.appendEntry(ids.a, { kind: "test.derived", data: text });
	}, context);
	result.reader = await observe(host, ids, from);

	// Holds on two documents with different windows: the earliest deadline arms; its fire stores both at once.
	now.at = 1100;
	from = host.published.length;
	await append(host.session, ids.a, "c", within(400));
	await append(host.session, ids.b, "x");
	const armed = host.armed();
	now.at = 1500;
	await host.fire();
	result.deadline = { armedBefore: armed, ...(await observe(host, ids, from)) };

	// A crash loses what is held: the Session fails and Storage keeps the last stored state.
	await append(host.session, ids.a, "d");
	const beforeCrash = { memory: await memory(host.session, ids), held: host.held() };
	(host.session as SessionImpl).fail(new Error("crash"));
	const end = await host.session.closed;
	try { await host.storage.close(context); } catch { /* the failed Session may have closed it */ }
	host = await open(path, now);
	result.crash = { before: beforeCrash, end: end.kind, reopened: await observe(host, ids, 0) };

	// An infinite window arms no timer; a clean close stores everything held.
	await append(host.session, ids.a, "e", within(Number.POSITIVE_INFINITY));
	const beforeClose = { memory: await memory(host.session, ids), held: host.held(), armed: host.armed() };
	await host.session.close(context);
	host = await open(path, now);
	result.close = { before: beforeClose, reopened: await observe(host, ids, 0) };

	// One deferred commit writing both documents: Pi holds each document.
	from = host.published.length;
	await host.session.commit(async tx => {
		(await tx.doc(TextDoc, ids.a)).text += "m";
		(await tx.doc(TextDoc, ids.b)).text += "m";
	}, context, DEFERRED);
	const multi = await observe(host, ids, from);
	await host.session.close(context);
	host = await open(path, now);
	result.multi = { ...multi, reopened: await observe(host, ids, 0) };
	await host.session.close(context);

	assert.deepEqual((result.held as { stored: unknown }).stored, { a: "", b: "" });
	assert.deepEqual((result.crash as { reopened: { stored: unknown } }).reopened.stored, { a: "abc", b: "x" });
	assert.deepEqual((result.close as { reopened: { stored: unknown } }).reopened.stored, { a: "abce", b: "x" });
	assert.deepEqual((result.reader as { published: unknown }).published, [["change:ab", "entry"]]);
	assert.deepEqual((result.deadline as { published: unknown }).published, [["change:abc", "change:x"]]);
	assert.equal((result.multi as { held: number }).held, 2);
	console.log(JSON.stringify(result, null, 2));
} finally {
	await rm(directory, { recursive: true, force: true });
}
