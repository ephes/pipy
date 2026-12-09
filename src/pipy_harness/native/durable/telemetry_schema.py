"""Durable telemetry vocabulary, Pi durable 1.5.0 (f9a26365)."""

# Adapted from Pi (MIT). See tests/fixtures/durable/UPSTREAM-LICENSE.txt.
from ..telemetry.schema import EventDefinition, TelemetrySchema

_ENTRY: EventDefinition = {
    "description": "A transcript entry was committed; content remains in the transcript.",
    "attributes": {
        "entry.id": {
            "type": "number",
            "required": True,
            "description": "Transcript entry ID.",
            "cardinality": "high",
        },
        "entry.kind": {
            "type": "string",
            "required": True,
            "description": "Entry kind.",
        },
    },
}

_SUBMISSION: EventDefinition = {
    "description": "A submission was settled.",
    "attributes": {
        "submission.id": {
            "type": "number",
            "required": True,
            "description": "Submission ID.",
            "cardinality": "high",
        },
        "status": {
            "type": "string",
            "required": True,
            "values": ["done", "unanswered"],
            "description": "Settlement.",
        },
        "answer.entry_id": {
            "type": "number",
            "required": False,
            "description": "Answer entry ID.",
            "cardinality": "high",
        },
    },
}

_REPORT: EventDefinition = {
    "description": "A report was raised; no error payload is recorded.",
    "attributes": {
        "type": {
            "type": "string",
            "required": True,
            "description": "Report kind (`Report.kind`).",
            "values": [
                "storage_failed",
                "task_faulted",
                "task_interrupted",
                "migration_failed",
                "task_outdated",
                "task_error",
                "extension_error",
                "host_error",
                "listener_error",
            ],
        },
        "reason": {
            "type": "string",
            "required": False,
            "description": "Fixed report reason, when present.",
            "values": [
                "threw",
                "restart_limit",
                "interrupted",
                "missing_task",
                "task_too_old",
                "migration_failed",
            ],
        },
        "extension": {
            "type": "string",
            "required": False,
            "description": "Registered extension name, when present.",
        },
        "task.id": {
            "type": "number",
            "required": False,
            "description": "Task ID, when present.",
            "cardinality": "high",
        },
    },
}

DURABLE_TELEMETRY_SCHEMA: TelemetrySchema = {
    "version": 1,
    "spans": {
        "pi.durable.submit": {
            "description": "Public submission admission: with its "
            "commit for submit(draft, context); "
            "the admission only for submit(tx, "
            "draft), whose result is provisional "
            "(a later throw or storage failure of "
            "the caller's commit leaves no "
            "submission) and whose commit events "
            "go to the caller's commit context. "
            "Inputs and continues start root "
            "traces linked to their callers; "
            "writes are children. Internal "
            "admissions emit phase events only.",
            "parents": {"kind": "any"},
            "startAttributes": {
                "submission.type": {
                    "type": "string",
                    "required": True,
                    "values": ["input", "write", "continue"],
                    "description": "Submission type.",
                },
                "conversation.id": {
                    "type": "number",
                    "required": True,
                    "description": "Conversation ID.",
                    "cardinality": "high",
                },
            },
            "endAttributes": {
                "submission.id": {
                    "type": "number",
                    "description": "Admitted submission ID.",
                    "cardinality": "high",
                },
                "result": {
                    "type": "string",
                    "values": ["queued", "placed", "done"],
                    "description": "Admission result; stale writes report done.",
                },
            },
            "events": {
                "pi.durable.entry": _ENTRY,
                "pi.durable.submission": _SUBMISSION,
                "pi.durable.report": _REPORT,
            },
            "status": {"default": "ok", "errorWhen": "Admission failed."},
        },
        "pi.durable.phase": {
            "description": "One task phase invocation, including "
            "its decision commit, never a wait or "
            "restart.",
            "parents": {"kind": "any"},
            "startAttributes": {
                "task.id": {
                    "type": "number",
                    "required": True,
                    "description": "Task ID.",
                    "cardinality": "high",
                },
                "task.name": {
                    "type": "string",
                    "required": True,
                    "description": "Registered task name.",
                },
                "phase": {
                    "type": "string",
                    "required": True,
                    "description": "Invoked checkpoint phase.",
                },
                "kind": {
                    "type": "string",
                    "required": True,
                    "values": ["run", "abort"],
                    "description": "Invocation kind.",
                },
                "attempt": {
                    "type": "number",
                    "required": False,
                    "description": "Checkpoint attempt, when present.",
                },
                "resumed": {
                    "type": "boolean",
                    "required": True,
                    "description": "First invocation of a task loaded in this process.",
                },
            },
            "endAttributes": {
                "outcome": {
                    "type": "string",
                    "description": "next=<phase>, "
                    "waiting, "
                    "sleeping, "
                    "done, "
                    "faulted, "
                    "or "
                    "aborted.",
                },
                "tool.name": {"type": "string", "description": "Called tool name."},
                "tool.call_id": {
                    "type": "string",
                    "description": "Transcript tool call ID.",
                    "cardinality": "high",
                },
            },
            "events": {
                "pi.durable.entry": _ENTRY,
                "pi.durable.submission": _SUBMISSION,
                "pi.durable.report": _REPORT,
                "pi.durable.checkpoint": {
                    "description": "The "
                    "running "
                    "checkpoint's "
                    "phase "
                    "changed "
                    "while "
                    "the "
                    "invocation "
                    "continued.",
                    "attributes": {
                        "phase": {
                            "type": "string",
                            "required": True,
                            "description": "Committed checkpoint phase.",
                        }
                    },
                },
                "pi.durable.replay": {
                    "description": "A "
                    "nested "
                    "tool "
                    "call "
                    "was "
                    "answered "
                    "from "
                    "its "
                    "stored "
                    "result.",
                    "attributes": {
                        "tool.name": {
                            "type": "string",
                            "required": True,
                            "description": "Called tool name.",
                        }
                    },
                },
            },
            "status": {
                "default": "ok",
                "errorWhen": "Faulted, failed, and orphaned "
                "outcomes use task_faulted, "
                "task_failed, and "
                "task_orphaned with a "
                "diagnostic capped at 500 "
                "characters. Aborted outcomes "
                "keep status ok.",
            },
        },
    },
    "metrics": {
        "pi.durable.reports": {
            "kind": "counter",
            "description": "Reports raised, grouped by their fixed kind.",
            "attributes": {"type": _REPORT["attributes"]["type"]},
        },
        "pi.durable.phase.duration": {
            "kind": "histogram",
            "unit": "ms",
            "description": "Duration of a phase invocation and its decision commit.",
            "attributes": {
                "task": {
                    "type": "string",
                    "required": True,
                    "description": "Registered task name.",
                },
                "phase": {
                    "type": "string",
                    "required": True,
                    "description": "Invoked checkpoint phase.",
                },
                "outcome": {
                    "type": "string",
                    "required": True,
                    "description": "Phase outcome.",
                },
            },
        },
        "pi.durable.tasks.active": {
            "kind": "upDownCounter",
            "description": "Live tasks held by this "
            "Harness; decremented at "
            "terminal settlement or close.",
            "attributes": {
                "task": {
                    "type": "string",
                    "required": True,
                    "description": "Registered task name.",
                }
            },
        },
    },
}
