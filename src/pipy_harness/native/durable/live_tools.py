"""The running tool round as Pi's ``pi.live`` shows it (DE43f2).

Pi durable 1.5.0 (pin ``f9a26365``, ``harness/live.ts``) presents the
current tool round in the conversation's ``pi.live`` document: ``tools``,
one ``ToolSlot`` per call of the round in call order, and ``nestedTools``,
one ``NestedToolSlot`` per nested call of a running call. Native keeps the
same facts elsewhere: the round's slots in the generation's
``pi.generation.round`` document, each call's running output, details and
diagnostics in its task's ``pi.tool.progress`` document, and a settled
nested call's result in its caller's ``pi.tool.nested-call`` document. This
module derives Pi's slots from them on the completed view's read line; it
writes nothing.

- A model call's slot is ``pending`` until its task runs (no task yet, or a
  ``pending`` task), ``running`` from the commit that starts it (which
  creates its progress; also while a subagent call holds ``completing``),
  ``sleeping`` while a gate holds it or its tool sleeps, ``waiting`` while
  its tool waits for nested calls (Pi 1.6), and ``done`` once its
  task is terminal, with its result entry when the task produced one. The
  slots exist from the tool-calling answer until the round closes.
- A nested call's slot exists while its caller has not settled (Pi removes
  a call's nested slots when it settles), in task order (a caller before
  its calls). Once done it has a ``summary`` (error flag, run time, up to
  500 characters of error text, the usage its result reports) and the stored result native keeps for its
  caller, which RPC writes as the nested ``tool_execution_end``.
- A progress document's output is the retained running output (bounded as
  every committed progress is, ``tool_progress_values``) and ``details``
  the last ``report_details`` value. A subagent call (DE31e) reports
  ``{"conversationId": child}`` there before it submits to the child.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal, cast

from pipy_harness.native.agent.messages import AgentMessageUsage

from .codec import OwnedJson
from .records import DocumentId
from .storage import DocumentQuery, Storage

Tree = dict[str, Any]
SlotStatus = Literal["pending", "running", "sleeping", "waiting", "done"]

PROGRESS_KIND = "pi.tool.progress"
NESTED_CALL_KIND = "pi.tool.nested-call"
# Pi ``NestedToolSummary.error``: up to 500 characters of error text.
SUMMARY_ERROR_CHARACTERS = 500


@dataclass(frozen=True, slots=True, repr=False)
class ToolProgress:
    """Pi ``SlotProgress`` without its identity: the retained running
    output, what the bounds dropped, the last details (``None`` when the
    call reported none) and its diagnostics."""

    output: str
    dropped_bytes: int
    dropped_lines: int
    details: OwnedJson | None
    diagnostics: OwnedJson


@dataclass(frozen=True, slots=True, repr=False)
class ToolSlot:
    """Pi ``ToolSlot``: one call of the current round, in call order.

    ``task_id`` is absent for a call not started yet (sequential round);
    ``entry_id`` is the result entry once done (absent when the task ended
    without one); ``assistant_id`` is the tool-calling answer's entry.
    """

    assistant_id: int
    call_id: str
    name: str
    status: SlotStatus
    task_id: int | None = None
    unoffered: bool = False
    entry_id: int | None = None
    progress: ToolProgress | None = None


@dataclass(frozen=True, slots=True)
class NestedToolSummary:
    """Pi ``NestedToolSummary``: how a nested call ended, with the usage
    its stored result reports (``None`` when it reports none; DE38b4)."""

    is_error: bool
    duration_ms: float | None = None
    error: str | None = None
    usage: AgentMessageUsage | None = None


@dataclass(frozen=True, slots=True, repr=False)
class NestedToolSlot:
    """Pi ``NestedToolSlot``: a call a running tool made (``<parent call
    ID>/<key>``). ``result`` is the stored native tool output its caller
    received (native; Pi keeps it in the caller's ``NestedCallDoc``)."""

    call_id: str
    name: str
    status: SlotStatus
    parent_call_id: str
    parent_task_id: int
    task_id: int
    arguments: OwnedJson
    progress: ToolProgress | None = None
    summary: NestedToolSummary | None = None
    result: OwnedJson | None = None


def _task_documents(storage: Storage, task_id: int, kind: str) -> list[Tree]:
    """The current documents of ``kind`` a task holds (records with value)."""
    found: list[Tree] = []
    cursor = None
    while True:
        page = storage.scan_documents(
            DocumentQuery(
                {
                    "scope": {"kind": "task", "taskId": task_id},
                    "at": "current",
                    "kind": kind,
                }
            ),
            128,
            cursor,
        )
        for record in page.items:
            document = storage.document(DocumentId(record.id))
            if document is None:
                raise ValueError("a listed document is missing")
            found.append(cast(Tree, document.to_tree()))
        cursor = page.next
        if cursor is None:
            return found


def _progress(storage: Storage, task_id: int) -> ToolProgress | None:
    """The task's committed progress; ``None`` without one, and for one this
    pipy cannot read (a newer or damaged document): recovery fences such a
    call, and the view shows its slot without progress instead of refusing."""
    from .tool_progress_values import progress

    documents = _task_documents(storage, task_id, PROGRESS_KIND)
    if len(documents) != 1 or documents[0]["version"] != 1:
        return None
    try:
        tree = cast(Tree, progress(documents[0]["value"]).thaw())
    except (ValueError, TypeError, KeyError):
        return None
    details = tree["details"]
    return ToolProgress(
        tree["output"],
        tree["droppedBytes"],
        tree["droppedLines"],
        OwnedJson(details["value"]) if details["present"] else None,
        OwnedJson(tree["diagnostics"]),
    )


def _status(row: Tree | None) -> SlotStatus:
    """A task runs from the commit that starts it until it is terminal; a
    parked call sleeps, or waits for nested calls (Pi 1.6)."""
    if row is None or row["state"]["status"] == "pending":
        return "pending"
    if row["state"]["status"] in ("sleeping", "waiting"):
        return cast(SlotStatus, row["state"]["status"])
    return "done" if row["state"]["status"] == "terminal" else "running"


def round_slots(
    storage: Storage,
    assistant_id: int,
    calls: list[tuple[str, str]],
    slots: list[Tree],
    rows: dict[int, Tree],
    result_of: Any,
) -> list[ToolSlot]:
    """The open round's slots; ``calls`` are its (call ID, tool name) in
    order, ``result_of(index)`` the result entry of a done call's task."""
    shown: list[ToolSlot] = []
    for index, ((call_id, name), slot) in enumerate(zip(calls, slots, strict=True)):
        if slot.get("callId", call_id) != call_id:
            raise ValueError("a round slot names another call")
        task_id = slot.get("taskId")
        if task_id is None:
            entry = slot.get("entryId")
            shown.append(
                ToolSlot(
                    assistant_id,
                    call_id,
                    name,
                    "pending" if entry is None else "done",
                    entry_id=entry,
                )
            )
            continue
        row = rows.get(task_id)
        live = None if row is None else _progress(storage, task_id)
        status = _status(row)
        shown.append(
            ToolSlot(
                assistant_id,
                call_id,
                name,
                status,
                task_id,
                slot.get("unoffered") is True,
                result_of(index) if status == "done" else None,
                # A terminal task's progress retired with it.
                live if status != "done" else None,
            )
        )
    return shown


def nested_slots(storage: Storage, rows: dict[int, Tree]) -> list[NestedToolSlot]:
    """Every nested call whose caller has not settled, in task order."""
    from .generation_tasks import nested_tool_input, tool_row

    shown: list[NestedToolSlot] = []
    settled: dict[int, dict[int, Tree]] = {}
    for task_id in sorted(rows):
        row = rows[task_id]
        if not tool_row(row) or row["input"].get("kind") != "nested":
            continue
        value = nested_tool_input(row["input"])
        caller = rows.get(value["parent"])
        if caller is None or caller["state"]["status"] == "terminal":
            continue
        if row.get("owner") != caller["id"]:
            raise ValueError("a nested call is not owned by its caller")
        call = value["call"]
        live = None
        summary = None
        result = None
        if row["state"]["status"] == "terminal":
            stored = settled.setdefault(caller["id"], _settled(storage, caller["id"]))
            found = stored.get(task_id)
            result = None if found is None else OwnedJson(found["output"])
            summary = _summary(found, row)
        else:
            live = _progress(storage, task_id)
        shown.append(
            NestedToolSlot(
                call["id"],
                call["name"],
                _status(row),
                value["parentCallId"],
                caller["id"],
                task_id,
                OwnedJson(call["arguments"]),
                live,
                summary,
                result,
            )
        )
    return shown


def _settled(storage: Storage, caller: int) -> dict[int, Tree]:
    """The caller's settled nested results by task (its key documents)."""
    found: dict[int, Tree] = {}
    for document in _task_documents(storage, caller, NESTED_CALL_KIND):
        value = document["value"]
        stored = value.get("result") if type(value) is dict else None
        if type(stored) is dict and type(stored.get("taskId")) is int:
            found[stored["taskId"]] = stored
    return found


def _summary(stored: Tree | None, row: Tree) -> NestedToolSummary:
    """How the nested call ended: its stored result, else its outcome."""
    if stored is None:
        from .tool_nested import fallback_result

        call = row["input"]["call"]
        fallback = fallback_result(call["id"], call["name"], row["state"]["outcome"])
        return NestedToolSummary(
            True, None, fallback.content[:SUMMARY_ERROR_CHARACTERS]
        )
    from .tool_output_values import project_tool_output
    from .tool_values import read_native_tool_output

    tree, outcome = read_native_tool_output(stored["output"])
    message = project_tool_output(tree, outcome)
    seconds = outcome.execution_seconds
    return NestedToolSummary(
        message.is_error,
        None if seconds is None else seconds * 1000,
        message.content.value[:SUMMARY_ERROR_CHARACTERS] if message.is_error else None,
        message.usage,
    )


__all__ = [
    "NestedToolSlot",
    "NestedToolSummary",
    "SlotStatus",
    "ToolProgress",
    "ToolSlot",
    "nested_slots",
    "round_slots",
]
