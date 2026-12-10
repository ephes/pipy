// Phase telemetry-v1 (DE39f): a Vitest setup file that records, per test of
// Pi's harness-telemetry, harness-telemetry-options and harness-reports test
// files, every InMemoryTelemetryContext the test creates and every report a
// Harness it opens receives (its fields and the exception's class name), and
// appends them as one JSON line to the file
// named by PIPY_TELEMETRY_CAPTURE. It changes no behaviour: the recorder is a
// plain subclass and the report sink forwards to the test's own onReport.
// durable_telemetry_comparison.py copies it into the snapshot for the run.
import { appendFileSync } from "node:fs";
import { Harness } from "@earendil-works/pi-durable";
import { afterEach, beforeEach, vi } from "vitest";

const state = vi.hoisted(() => ({
	recorders: [] as { getSpans(): any[]; getMetrics(): any[] }[],
	reports: [] as Record<string, unknown>[],
}));

vi.mock("@earendil-works/pi-telemetry", async (importOriginal) => {
	const original: any = await importOriginal();
	class Recorded extends original.InMemoryTelemetryContext {
		constructor() {
			super();
			state.recorders.push(this as any);
		}
	}
	return { ...original, InMemoryTelemetryContext: Recorded };
});

const open = Harness.open;
(Harness as any).open = function (this: unknown, storage: unknown, options: any, ...rest: unknown[]) {
	const sink = options?.onReport;
	return (open as any).call(
		this,
		storage,
		{
			...options,
			onReport: (report: any) => {
				// The exception's class name, never its message.
				const { error, ...fields } = report;
				state.reports.push({ ...structuredClone(fields), error: errorClass(error) });
				return sink?.(report);
			},
		},
		...rest,
	);
};

function errorClass(error: unknown): string {
	if (error === null || (typeof error !== "object" && typeof error !== "function")) return typeof error;
	return (error as { constructor?: { name?: unknown } }).constructor?.name === undefined
		? "Object"
		: String((error as { constructor: { name: unknown } }).constructor.name);
}

beforeEach(() => {
	state.recorders.length = 0;
	state.reports.length = 0;
});

afterEach((context) => {
	const out = process.env.PIPY_TELEMETRY_CAPTURE;
	if (!out) throw new Error("PIPY_TELEMETRY_CAPTURE is not set");
	const recorders = state.recorders.map((recorder) => ({
		spans: recorder.getSpans().map((span) => ({
			id: span.id,
			parentId: span.parentId,
			context: span.context,
			parentContext: span.parentContext,
			links: span.links,
			name: span.name,
			attributes: span.attributes,
			events: span.events,
			status: span.status,
			settled: span.settled,
		})),
		metrics: recorder.getMetrics().map((metric) => ({
			kind: metric.kind,
			name: metric.name,
			value: metric.value,
			attributes: metric.attributes,
		})),
	}));
	appendFileSync(
		out,
		`${JSON.stringify({ file: context.task.file?.name, name: context.task.name, recorders, reports: state.reports })}\n`,
	);
});
