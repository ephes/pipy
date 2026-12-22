"""Actual CLI/SQLite retained reporting producer, with only synthetic tool/HTTP ports."""

from __future__ import annotations

import json
import sqlite3
import sys
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))
from durable_reference import headless_native as base  # noqa: E402

from pipy_harness.native.agent.content import ImageContent, TextContent  # noqa: E402
from pipy_harness.native.agent.tool_details import NO_TOOL_DETAILS  # noqa: E402
from pipy_harness.native.durable.tool_execution import PROGRESS_DOC  # noqa: E402
from pipy_harness.native.durable.tool_output_values import OutputLimits  # noqa: E402
from pipy_harness.native.tools.base import RETAINED_OUTPUT  # noqa: E402

# The one-pixel PNG of the Node driver's signed case.
SIGNED_IMAGE = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="


def run(recipe, output):
    rows = []
    for case in recipe["cases"]:
        folder = output / "stores/native" / case["id"]
        records = output / "native-records" / case["id"]
        base.authority(folder)
        effects = {"calls": [], "applications": {}, "prepares": []}
        owner = []
        reports = []
        held = [False, base.parent.threading.Event(), base.parent.threading.Event()]

        class Tool(base.parent.tools.Tool):
            def invoke(self, request, context):
                result = super().invoke(request, context)
                if "signed" in case:
                    pass  # P15 S4: the result carries its own signed content
                elif "lines" in case:
                    # P16 truncation: more lines than the 2000-line window.
                    for _ in range(case["lines"]):
                        context.output_sink("l\n")
                else:
                    context.output_sink("partial-")
                    context.output_sink("body")
                context.report_diagnostic(
                    severity="info", message="reported-note", code="fixture_report"
                )
                if "reportedDetails" in case:
                    context.report_details(case["reportedDetails"])
                    task_id = effects["calls"][-1]["task"]
                    committed = (
                        owner[0].snapshot(PROGRESS_DOC, task_id=task_id).value.thaw()
                    )
                    reports.append({"operation": "details-ack", "committed": committed})
                if case["final"] == "throw":
                    raise RuntimeError("fixture-thrown-error")
                context.report_diagnostic(
                    severity="warning", message="final-note", code="fixture_final"
                )
                if "signed" in case:
                    # P15 S4: an image and a signed text above the window.
                    text = "s\n" * case["signed"]
                    return replace(
                        result,
                        output_text=text,
                        blocks=(
                            ImageContent(SIGNED_IMAGE, "image/png"),
                            TextContent(text, "fixture-signature"),
                        ),
                        details=NO_TOOL_DETAILS,
                    )
                # P16: omit the output, as Pi's fixture does; the executor
                # uses the retained "partial-body".
                return replace(
                    result,
                    output_text=RETAINED_OUTPUT,
                    details=None if case["final"] == "null" else NO_TOOL_DETAILS,
                )

        port = Tool("value", effects, owner, held)
        # Pi's output limits (DE33f): the window keeps the beginning and a cut
        # result gets the truncated diagnostic, as Pi's fixture tool does.
        registry = {
            "value": base.parent.ToolRegistration(
                port, "fixture.value", "1", "safe", OutputLimits(pi=True)
            )
        }
        base.durable_product_store.builtin_registrations = lambda: registry
        original_create = base.durable_cli.create_durable_product_session

        async def create(*args, **kwargs):
            product = await original_create(*args, **kwargs)
            owner[:] = [product._session]
            return product

        base.durable_cli.create_durable_product_session = create
        wire = base.parent.tools.Wire({"names": ["value"]})
        base.install_wire(wire)
        path = folder / "store.sqlite"
        common = ["--store", str(path), "--workspace", str(folder), "--format", "json"]
        try:
            code, first = base.invoke(
                records,
                "start",
                [
                    "start",
                    *common,
                    "--provider",
                    "openai",
                    "--model",
                    "gpt-test",
                    "--prompt",
                    "input",
                ],
            )
            assert code == 0
            before = {
                "providers": len(wire.calls),
                "calls": len(effects["calls"]),
                "prepares": len(effects["prepares"]),
            }
            code, repeated = base.invoke(records, "resume", ["resume", *common])
            assert code == 0
            after = {
                "providers": len(wire.calls),
                "calls": len(effects["calls"]),
                "prepares": len(effects["prepares"]),
            }
            with sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True) as db:
                db.execute("PRAGMA query_only=ON")
                tasks = [
                    json.loads(row[0])
                    for row in db.execute("SELECT record FROM tasks ORDER BY id")
                ]
                entries = [
                    json.loads(row[0])
                    for row in db.execute("SELECT record FROM entries ORDER BY id")
                ]
            final = next(
                entry for entry in reversed(entries) if entry["kind"] == "pi.assistant"
            )
            raw = {
                "first": first,
                "repeated": repeated,
                "before": before,
                "after": after,
                "tasks": tasks,
                "entries": entries,
                "next_request": final["data"]["request"],
                "wire": wire.calls,
                "effects": effects,
                "reports": reports,
                "native_return_shape": "throws"
                if case["final"] == "throw"
                else "explicit-signed-output"
                if "signed" in case
                else "omitted-output",
            }
            base.dump(records / "raw.json", raw)
            rows.append({"id": case["id"], "raw": raw})
        finally:
            base.durable_cli.create_durable_product_session = original_create
    base.dump(output / "native-raw.json", rows)
    base.dump(output / "native-modules.json", base.parent.native_modules())


if __name__ == "__main__":
    run(json.loads(Path(sys.argv[1]).read_text()), Path(sys.argv[2]))
