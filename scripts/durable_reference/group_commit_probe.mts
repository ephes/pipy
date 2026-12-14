/** DE45f: Pi group-commit conc probe (group-commit.md §9) on the pinned Pi source.
 * MIT (c)2025 Mario Zechner; see tests/fixtures/durable/UPSTREAM-LICENSE.txt.
 *
 * Run from the root of a private snapshot of Pi f9a26365 (copied there by
 * scripts/durable_group_commit_probe.py): one Harness over one Session, a
 * faux model that streams its final answer, N independent conversations that
 * each run one interaction at once (one tool, or three parallel tools), and
 * a Storage wrapper that sleeps DELAY ms before each storage call and records
 * the batches per call. The serial control is the same file in a snapshot
 * whose `MAX_OUTSTANDING` is 1. Prints one JSON object.
 */
import assert from 'node:assert/strict';
import {performance} from 'node:perf_hooks';
import {setTimeout as sleep} from 'node:timers/promises';
import {mkdtempSync, rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';

const [workload, countText, delayText, backend] = process.argv.slice(2);
const conversations = Number(countText), delay = Number(delayText);
assert.ok(workload === 'one-tool' || workload === 'three-tools');
assert.ok(Number.isInteger(conversations) && conversations > 0);
assert.ok(backend === 'memory' || backend === 'sqlite');
const tools = workload === 'one-tool' ? 1 : 3;
const ANSWER = 'probe answer streamed in chunks of sixteen characters.';

const t0 = performance.now();
const {Harness} = await import('./packages/durable/src/harness/harness.ts');
const {createRegistry} = await import('./packages/durable/src/harness/registry.ts');
const {defineExtension, defineTool} = await import('./packages/durable/src/harness/define.ts');
const {MemoryStorage} = await import('./packages/durable/src/storage/memory.ts');
const {openNodeSqliteStorage} = await import('./packages/durable/src/storage/sqlite/node.ts');
const {createModels, fauxProvider, fauxAssistantMessage, fauxToolCall} = await import('@earendil-works/pi-ai');
const {obj, opt, str} = await import('@earendil-works/pi-schema');
const {BACKGROUND_CONTEXT: context} = await import('@earendil-works/chord/context');
const imported = performance.now();

const dir = mkdtempSync(join(tmpdir(), 'pipy-de45f-pi-'));
const raw = backend === 'memory' ? new MemoryStorage() : await openNodeSqliteStorage(join(dir, 'probe.sqlite'));

// Every Storage method that returns a promise is one storage call, except close.
const READS = ['conversation', 'scanConversations', 'entry', 'findLatestHeadMarker', 'scanEntries', 'task',
	'scanTasks', 'submission', 'scanSubmissions', 'submissionByRequest', 'findDocument', 'document', 'scanDocuments'];
let measuring = false;
const calls = {commit: 0, read: 0}, batches: number[] = [], intervals: [number, number][] = [], seqs: number[] = [];
const storage: any = new Proxy(raw, {get(target: any, property, receiver) {
	const value = Reflect.get(target, property, receiver);
	if (typeof value !== 'function') return value;
	if (property === 'commit') return async (parts: any[], receive: any, ctx: any) => {
		const start = performance.now();
		if (delay > 0) await sleep(delay);
		try {
			return await value.call(target, parts, (index: number, seq: number) => { seqs.push(seq); receive(index, seq); }, ctx);
		} finally {
			if (measuring) { calls.commit++; batches.push(parts.length); intervals.push([start, performance.now()]); }
		}
	};
	if (READS.includes(property as string)) return async (...args: any[]) => {
		const start = performance.now();
		if (delay > 0) await sleep(delay);
		try { return await value.apply(target, args); }
		finally { if (measuring) { calls.read++; intervals.push([start, performance.now()]); } }
	};
	return value.bind(target);
}});

const faux = fauxProvider({api: 'openai-completions', tokenSize: {min: 4, max: 4}});
const models = createModels(); models.setProvider(faux.provider);
const respond = (transcript: any) => {
	const last = transcript.messages[transcript.messages.length - 1];
	if (last.role === 'user') return fauxAssistantMessage(
		Array.from({length: tools}, (_, i) => fauxToolCall(`probe_${i}`, {text: 'x'}, {id: `call-${i}`})),
		{stopReason: 'toolUse'});
	return fauxAssistantMessage(ANSWER);
};
let invocations = 0;
const registry = createRegistry();
registry.install(defineExtension({name: 'fixture.probe', tools: Array.from({length: tools}, (_, i) => defineTool({
	name: `probe_${i}`, description: 'probe tool', parameters: obj({text: opt(str())}),
	execute: async () => { invocations++; return {output: [{type: 'text', text: 'ok'}]}; },
}))}));
const reports: unknown[] = [];
const harness = await Harness.open(storage, {models, registry, onReport: (r: any) => { reports.push(String(r?.kind ?? r)); }}, context);
const agent = {model: {provider: 'faux', modelId: 'faux-1'}};

async function interaction(conversation: any) {
	const start = performance.now();
	const submission = await (await conversation.submit({type: 'input', content: 'go'}, context)).wait(context);
	await conversation.waitForIdle(context);
	// Seqs arrive in increasing order: the newest durable one when the wait resolved.
	const durable = seqs.length ? seqs[seqs.length - 1] : 0;
	return {start, end: performance.now(), status: submission.status, durable};
}

let result: any;
const observed: {id: any, entries: any[], durable: number}[] = [];
// An entry as Storage holds it: the whole record and its commit seq (read from
// the unwrapped Storage, outside the timed phase).
const storedRecord = async (storage: any, id: any) => {
	const found: any = await storage.entry(id, context);
	assert.ok(found !== undefined, `entry ${id} not stored`);
	return structuredClone(found);
};
try {
	// Cold: open, one warm-up interaction, then the measured conversations' creation.
	faux.setResponses(Array.from({length: 2}, () => respond));
	const warm = await harness.root(context, {agent});
	const warmed = await interaction(warm);
	assert.equal(warmed.status, 'done');
	const created: any[] = [];
	for (let i = 0; i < conversations; i++) {
		created.push(await harness.createConversation({ownership: {kind: 'ownerless'}, agent} as any, context));
	}
	const cold = performance.now();
	invocations = 0;
	faux.setResponses(Array.from({length: 2 * conversations}, () => respond));
	measuring = true;
	const begin = performance.now();
	const runs = await Promise.all(created.map(interaction));
	const end = performance.now();
	measuring = false;
	// Correctness first: every run done, one tool result per call, one streamed answer each.
	const histories: string[][] = [];
	for (const [index, conversation] of created.entries()) {
		const page = await conversation.entries({}, 1000, undefined, context);
		assert.equal(page.next, undefined);
		const history = [...page.items].reverse();
		histories.push(history.map((e: any) => e.kind));
		if (backend === 'sqlite') {
			const records: any[] = [];
			for (const e of history) records.push(await storedRecord(raw, e.id));
			observed.push({id: conversation.id, entries: records, durable: runs[index].durable});
		}
		const answers = history.filter((e: any) => e.kind === 'pi.assistant');
		const text = (answers[answers.length - 1].model[0] as any).content.map((b: any) => b.text ?? '').join('');
		assert.equal(text, ANSWER);
		// Causal publication: the run's wait resolved after its last entry was stored.
		const lastEntry: any = await raw.entry(history[history.length - 1].id, context);
		assert.ok(lastEntry !== undefined && lastEntry.commitSeq <= runs[index].durable, 'published before stored');
	}
	assert.ok(runs.every(r => r.status === 'done'));
	assert.equal(invocations, conversations * tools);
	const toolResults = histories.flat().filter(k => k === 'pi.tool-result').length;
	assert.equal(toolResults, conversations * tools);
	// Separate sequences: every received seq unique and increasing.
	for (let i = 1; i < seqs.length; i++) assert.ok(seqs[i] > seqs[i - 1], 'seqs not increasing');
	const seqsTotal = seqs.length;
	result = {
		engine_side: 'pi', workload, conversations, delay_ms: delay, backend,
		import_s: (imported - t0) / 1000, cold_s: (cold - imported) / 1000, elapsed_s: (end - begin) / 1000,
		run_latency_s: runs.map(r => (r.end - r.start) / 1000),
		completed_runs: runs.length, invocations, tool_results: toolResults,
		answers: histories.filter(h => h[h.length - 1] === 'pi.assistant').length,
		history_kinds: [...new Set(histories.map(h => h.join(',')))],
		storage_calls: calls, batch_sizes: batches, commits: batches.reduce((a, b) => a + b, 0),
		storage_intervals_s: intervals.map(([a, b]) => [(a - begin) / 1000, (b - begin) / 1000]),
		seqs_received: seqsTotal, reports,
	};
} finally {
	await harness.close(context);
	await harness.closed;
}
// Stored-prefix recovery: the reopened file holds every measured entry, each at
// a seq the run received before its wait ended.
if (backend === 'sqlite') {
	const reopened = await openNodeSqliteStorage(join(dir, 'probe.sqlite'));
	let found = 0, cursor: any = undefined, entries = 0;
	do {
		const page: any = await reopened.scanConversations({}, 1000, cursor, context);
		found += page.items.length; cursor = page.next;
	} while (cursor !== undefined);
	for (const run of observed) {
		const page: any = await reopened.scanEntries({conversationId: run.id, order: 'ascending'} as any, 1000, undefined, context);
		assert.equal(page.next, undefined);
		const again: any[] = [];
		for (const e of page.items) again.push(await storedRecord(reopened, e.id));
		// The full records and their exact seqs survive reopen (strict equality).
		assert.deepStrictEqual(again, run.entries, 'reopened entries differ');
		for (const record of again) assert.ok(record.commitSeq <= run.durable, 'an entry stored after its run ended');
		entries += page.items.length;
	}
	await reopened.close(context);
	result.reopened_conversations = found;
	result.reopened_entries = entries;
	assert.equal(found, conversations + 1);
}
rmSync(dir, {recursive: true, force: true});
process.stdout.write(JSON.stringify(result) + '\n');
