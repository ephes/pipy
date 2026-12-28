"""Session-line-only direct model-tool graph checks; no general DE15 scheduler."""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from typing import Any, cast

from pipy_harness.native.agent.content import ProductContent
from pipy_harness.native.agent.identity import AGENT_TOOL_REQUEST_ID_PREFIX
from pipy_harness.native.agent.messages import (
    AgentAssistantMessage,
    AgentToolCall,
    AgentToolResultMessage,
)
from pipy_harness.native.agent.request import AgentProviderRequestSnapshot

from .canonical_codec import decode_canonical, encode_canonical
from .checkpoint_codec import decode_checkpoint
from .codec import OwnedJson
from .generation_tasks import (
    GENERATION_NAME,
    TOOL_NAME,
    frame_version,
    generation_row,
    is_nested,
    model_input,
    nested_tool_input,
    tool_input,
    tool_row,
)
from .records import EntryRecord, safe_integer
from .session_core import AsyncTx
from .tool_output_values import ending_error, project_tool_output
from .tool_values import (
    checkpoint,
    entry_tool_output,
    match_result,
    refuse,
)
from .verified_failure import CARRIER, entry_failure, projection, verified_error

Tree = dict[str, Any]
LIVE = ("pending", "running", "waiting", "sleeping", "completing")


@dataclass(frozen=True, slots=True)
class ModelCall:
    parent: Tree
    call: AgentToolCall
    snapshot: AgentProviderRequestSnapshot
    round: Tree
    has_descendants: bool = False


async def entry(
    tx: AsyncTx, id: int, entries: dict[int, EntryRecord] | None = None
) -> EntryRecord | None:
    staged = next((e for e in tx.staged_entries() if e.id == id), None)
    if staged is not None:
        return staged
    return await tx.entry(id) if entries is None else entries.get(id)


def overlay(rows: list[Tree], tx: AsyncTx) -> list[Tree]:
    merged = {r["id"]: r for r in rows}
    merged.update({r.id: r.to_tree() for r in tx.staged_tasks()})
    return list(merged.values())


async def round_context(
    tx: AsyncTx,
    parent: Tree,
    entries: dict[int, EntryRecord] | None = None,
    *,
    aborting: bool = False,
) -> tuple[Tree, AgentAssistantMessage, AgentProviderRequestSnapshot]:
    from .generation import ROUND_DOC

    if not generation_row(parent) or parent["abortRequested"] is not aborting:
        refuse()
    state = parent["state"]
    if state["status"] not in ("waiting", "running", "pending"):
        refuse()
    saved = state["checkpoint"]
    if aborting and type(saved) is dict and saved.get("phase") == "blocked":
        saved = {**saved, "phase": "tools"}
    frame = decode_checkpoint(
        saved,
        name=GENERATION_NAME,
        version=frame_version(saved, parent["version"]),
        phase="tools",
        role="provider_outcome",
    )
    round_value = (await tx.doc(ROUND_DOC, task_id=parent["id"])).snapshot().thaw()
    if type(round_value) is not dict or set(round_value) != {
        "assistant",
        "tools",
        "slots",
    }:
        refuse()
    if state["status"] == "waiting" and (
        state["policy"] != "allSettled" or state["on"] != round_value["tools"]
    ):
        refuse()
    found = await entry(tx, round_value["assistant"], entries)
    if found is None:
        refuse()
    tree = cast(Tree, found.to_tree())
    if (
        tree["conversationId"] != parent["conversationId"]
        or tree.get("byTaskId") != parent["id"]
        or tree["kind"] != "pi.assistant"
    ):
        refuse()
    assistant = decode_canonical(tree["model"][0])
    snapshot = decode_canonical(tree["data"]["request"])
    if (
        type(assistant) is not AgentAssistantMessage
        or type(snapshot) is not AgentProviderRequestSnapshot
    ):
        refuse()
    stored = tree["data"]["receipt"]
    stored["phase"] = "tools"
    if OwnedJson(stored) != OwnedJson(frame.to_tree()):
        refuse()
    _round_calls(round_value, assistant, snapshot)
    return round_value, assistant, snapshot


def _round_calls(
    round_value: Tree,
    assistant: AgentAssistantMessage,
    snapshot: AgentProviderRequestSnapshot,
) -> None:
    # Call IDs may repeat in a store written before answers got unique ones
    # (``generation.unique_call_ids``): a slot's position names its call.
    calls = assistant.tool_calls
    if len(calls) != len(round_value["slots"]):
        refuse()
    if type(round_value["slots"]) is not list or type(round_value["tools"]) is not list:
        refuse()
    for id in round_value["tools"]:
        safe_integer(id)
    tools = []
    waiting = False
    for call, slot in zip(calls, round_value["slots"], strict=True):
        task = _slot_task(call, slot, snapshot)
        if task is None:
            waiting = True
        elif waiting:
            # A sequential round starts its calls in call order.
            refuse()
        elif task >= 0:
            tools.append(task)
    if tools != round_value["tools"] or len(set(tools)) != len(tools):
        refuse()


def _slot_task(
    call: AgentToolCall, slot: Tree, snapshot: AgentProviderRequestSnapshot
) -> int | None:
    """A slot's task ID, ``-1`` for a result the generation wrote itself
    (before DE25), ``None`` for a call not started yet."""
    if type(slot) is not dict or slot.get("callId") != call.provider_correlation_id:
        refuse()
    offered = snapshot.authorizes(call.tool_name)
    if set(slot) == {"callId", "entryId"} and not offered:
        safe_integer(slot["entryId"])
        return -1
    # DE25: every call has a task, flagged when its request did not offer
    # the tool; a sequential round starts them one at a time.
    flagged = slot.get("unoffered") is True
    if (
        ("unoffered" in slot and not flagged)
        or flagged is offered
        or not set(slot) <= {"callId", "taskId", "unoffered"}
    ):
        refuse()
    if "taskId" not in slot:
        return None
    return safe_integer(slot["taskId"])


def started(slot: Tree) -> bool:
    """A slot whose call has a task or a result; the rest of a sequential
    round waits in call order (Pi ``pending``)."""
    return "taskId" in slot or "entryId" in slot


def owned_child(
    parent: Tree, assistant_id: int, call: AgentToolCall, slot: Tree, rows: list[Tree]
) -> Tree:
    """Validate the actual owned link independently of child progress."""
    child = next((r for r in rows if r["id"] == slot["taskId"]), None)
    if (
        child is None
        or child.get("owner") != parent["id"]
        or child["conversationId"] != parent["conversationId"]
        or not tool_row(child)
        or child["input"]
        != model_input(
            assistant_id, call.provider_correlation_id, slot.get("unoffered") is True
        )
    ):
        refuse()
    assert child is not None
    return child


def _failed_error(data: Tree, child: Tree, rows: list[Tree]) -> Tree:
    verified = entry_failure(data)
    if verified is not None:
        if any(r.get("owner") == child["id"] for r in rows):
            refuse()
        return verified_error(verified)
    raw = entry_tool_output(data)[0]
    if raw["version"] != 2 or raw["ending"] not in ("failed", "interrupted"):
        refuse()
    return ending_error(raw)


def _child_result_id(
    parent: Tree,
    assistant_id: int,
    call: AgentToolCall,
    slot: Tree,
    rows: list[Tree],
    found: EntryRecord | None = None,
) -> int | None:
    child = owned_child(parent, assistant_id, call, slot, rows)
    state = child["state"]
    if state["status"] != "terminal":
        return None
    terminal = state["outcome"]
    if terminal["status"] not in ("completed", "failed"):
        return None
    if terminal["status"] == "failed" and "result" not in terminal:
        return None
    output = state["outcome"]["result"]
    if type(output) is not dict or output.get("kind") != "model":
        refuse()
    id = safe_integer(output.get("entryId"))
    if terminal["status"] == "failed":
        if found is None or found.id != id:
            refuse()
        result_value(found, parent, assistant_id, call, slot)
        data = cast(Tree, found.to_tree())["data"]
        error = _failed_error(data, child, rows)
        if (
            set(terminal) != {"status", "error", "result"}
            or terminal["error"] != error
            or set(output) != {"kind", "entryId"}
            or (
                child["abortRequested"]
                and not (parent["abortRequested"] and CARRIER in data)
            )
            or child["background"]
            or child.get("abandonOnRestart")
            # Its ended nested calls stay owned by it (DE24c).
            or _descendants(child, rows)
        ):
            refuse()
    elif found is not None:
        raw = entry_tool_output(cast(Tree, found.to_tree())["data"])[0]
        if raw.get("version") == 2 and raw.get("ending") != "completed":
            refuse()
    return id


def aborted_result_id(
    parent: Tree,
    assistant_id: int,
    call: AgentToolCall,
    slot: Tree,
    rows: list[Tree],
    by_id: dict[int, EntryRecord],
) -> int | None:
    """The result a model call's task saved from its receipt when an abort
    ended it (``tool_abort.settle_aborted_tool``), validated as its own
    result; ``None`` when it has none. The completed view reads it before
    and after the generation's abort handler closes the round (DE43c4)."""
    child = owned_child(parent, assistant_id, call, slot, rows)
    state = child["state"]
    ending = state.get("outcome", {}) if state["status"] == "terminal" else {}
    written = ending.get("result")
    if ending.get("status") != "aborted" or written is None:
        return None
    if (
        not child["abortRequested"]
        or type(written) is not dict
        or set(written) != {"kind", "entryId"}
        or written["kind"] != "model"
        or _descendants(child, rows)
    ):
        refuse()
    found = by_id.get(safe_integer(written["entryId"]))
    if found is None:
        refuse()
    assert found is not None
    result_value(found, parent, assistant_id, call, slot)
    return found.id


def aborted_round_slot(
    found: EntryRecord,
    parent: Tree,
    assistant_id: int,
    call: AgentToolCall,
    offered: bool,
    rows: list[Tree],
) -> Tree:
    """The slot of a call in the round a generation's abort handler closed
    (``generation._close_aborted_round``, DE43c4): the result its task's
    abort saved from a receipt, its task's own result, or the one the
    generation wrote (``unstarted_result`` for a call never started,
    ``ended_result`` for one whose task ended without a result), each
    validated as that writer writes it."""
    from .tool_rounds import ended_result, unstarted_result

    flagged = not offered
    tree = cast(Tree, found.to_tree())
    child = _round_child(
        parent,
        model_input(assistant_id, call.provider_correlation_id, flagged),
        tree,
        rows,
    )
    slot: Tree = {"callId": call.provider_correlation_id}
    if flagged:
        slot["unoffered"] = True
    if child is not None:
        slot["taskId"] = child["id"]
        owned_child(parent, assistant_id, call, slot, [child])
    if child is not None and tree.get("byTaskId") == child["id"]:
        by_id = {found.id: found}
        if aborted_result_id(
            parent, assistant_id, call, slot, rows, by_id
        ) != found.id and (
            child_result_id(parent, assistant_id, call, slot, rows, by_id) != found.id
        ):
            refuse()
        return slot
    if tree.get("byTaskId") != parent["id"]:
        refuse()
    if child is not None and child["state"]["status"] != "terminal":
        refuse()
    ending = {} if child is None else child["state"]["outcome"]
    if "result" in ending:
        refuse()
    harness = (
        unstarted_result(call, slot)
        if child is None or flagged
        else ended_result(call, ending)
    )
    if _written(tree, harness):
        return slot
    if child is not None or not flagged:
        refuse()
    return _inline_slot(found, tree, parent, assistant_id, call)


def _round_child(
    parent: Tree, expected: Tree, tree: Tree, rows: list[Tree]
) -> Tree | None:
    """The call's task: the one that wrote the result, else the newest (an
    operator's tool retry replaces the call's task with a new one of the
    same owner and input, ``resolution._replace``)."""
    children = [
        r
        for r in rows
        if r.get("owner") == parent["id"] and tool_row(r) and r["input"] == expected
    ]
    writer = next((r for r in children if r["id"] == tree.get("byTaskId")), None)
    return writer or max(children, key=lambda r: r["id"], default=None)


def _inline_slot(
    found: EntryRecord,
    tree: Tree,
    parent: Tree,
    assistant_id: int,
    call: AgentToolCall,
) -> Tree:
    """A pre-DE25 round's inline result of an unoffered call, which the
    abort handler keeps: the message that writer wrote (DE08 round
    admission), read as the round reader reads it."""
    legacy = AgentToolResultMessage(
        AGENT_TOOL_REQUEST_ID_PREFIX + "legacy",
        call.tool_name,
        ProductContent("Tool is not available"),
        call.provider_correlation_id,
        True,
        details={"code": "tool_unavailable"},
    )
    if not _written(tree, legacy):
        refuse()
    inline: Tree = {"callId": call.provider_correlation_id, "entryId": found.id}
    result_value(found, parent, assistant_id, call, inline)
    return inline


def _written(tree: Tree, expected: AgentToolResultMessage) -> bool:
    """Whether the entry stores exactly ``expected``: its canonical model
    value (every persisted field) but the generated request ID."""
    model = tree.get("model")
    if tree.get("kind") != "pi.tool-result" or type(model) is not list:
        return False
    if len(model) != 1:
        return False
    message = decode_canonical(model[0])
    if type(message) is not AgentToolResultMessage:
        return False
    own = replace(expected, tool_request_id=message.tool_request_id)
    return OwnedJson(model[0]) == OwnedJson(
        encode_canonical(own, codec_version=model[0]["codec_version"])
    )


def child_result_id(
    parent: Tree,
    assistant_id: int,
    call: AgentToolCall,
    slot: Tree,
    rows: list[Tree],
    entries: dict[int, EntryRecord],
) -> int | None:
    child = owned_child(parent, assistant_id, call, slot, rows)
    output = child["state"].get("outcome", {}).get("result")
    found = (
        entries.get(output["entryId"])
        if type(output) is dict and type(output.get("entryId")) is int
        else None
    )
    id = _child_result_id(parent, assistant_id, call, slot, rows, found)
    if id is not None:
        if found is None:
            refuse()
        result_value(found, parent, assistant_id, call, slot)
    return id


async def result(
    tx: AsyncTx,
    parent: Tree,
    assistant_id: int,
    call: AgentToolCall,
    slot: Tree,
    rows: list[Tree],
    entries: dict[int, EntryRecord] | None = None,
) -> tuple[int, AgentToolResultMessage]:
    # Candidate acquisition is not result-bearing authorization. The shared
    # predicate runs only after its actual entry/receipt have been captured.
    if "taskId" in slot:
        child = owned_child(parent, assistant_id, call, slot, rows)
        output = child["state"].get("outcome", {}).get("result")
        if type(output) is not dict:
            refuse()
        id = safe_integer(output.get("entryId"))
    else:
        id = slot["entryId"]
    found = await entry(tx, id, entries)
    if found is None:
        refuse()
    if (
        "taskId" in slot
        and _child_result_id(parent, assistant_id, call, slot, rows, found) != id
    ):
        refuse()
    return id, result_value(found, parent, assistant_id, call, slot)


async def round_results(tx: AsyncTx, parent: Tree, rows: list[Tree]) -> Any:
    """The round of the generation ``parent`` and the results of its started
    calls in call order; a sequential round's later calls have none yet. A
    call that ended without a result has the message the generation writes
    for it, with ``None`` instead of an entry ID."""
    from .tool_rounds import closing_result

    value, assistant, snapshot = await round_context(tx, parent)
    rows = overlay(rows, tx)
    outputs: list[tuple[int | None, AgentToolResultMessage]] = []
    for call, slot in zip(assistant.tool_calls, value["slots"], strict=True):
        if not started(slot):
            break
        if ended_without_result(slot, rows):
            child = owned_child(parent, value["assistant"], call, slot, rows)
            message = closing_result(call, slot, child["state"]["outcome"])
            outputs.append((None, message))
            continue
        outputs.append(await result(tx, parent, value["assistant"], call, slot, rows))
    return value, assistant, snapshot, tuple(outputs)


def result_value(
    found: EntryRecord,
    parent: Tree,
    assistant_id: int,
    call: AgentToolCall,
    slot: Tree,
) -> AgentToolResultMessage:
    """Pure owned-entry validation shared with committed observation."""
    tree = cast(Tree, found.to_tree())
    if (
        tree["conversationId"] != parent["conversationId"]
        or tree["kind"] != "pi.tool-result"
        or len(tree["model"]) != 1
    ):
        refuse()
    message = decode_canonical(tree["model"][0])
    if type(message) is not AgentToolResultMessage:
        refuse()
    match_result(message, call)
    if "taskId" in slot:
        if tree.get("byTaskId") != slot["taskId"]:
            refuse()
        verified = entry_failure(tree["data"])
        if verified is None:
            full, actual, recorded_call, key = entry_tool_output(tree["data"])
            if type(key) is not str or not key:
                refuse()
            expected = project_tool_output(full, actual)
        else:
            recorded_call = verified["call"]
            expected = projection(verified)
        if recorded_call != model_input(
            assistant_id, call.provider_correlation_id, slot.get("unoffered") is True
        ):
            refuse()
        if OwnedJson(tree["model"][0]) != OwnedJson(
            encode_canonical(
                expected,
                codec_version=tree["model"][0]["codec_version"],
            )
        ):
            refuse()
    elif (
        tree.get("byTaskId") != parent["id"]
        or not message.is_error
        or message.details != {"code": "tool_unavailable"}
    ):
        refuse()
    return message


async def _ordered_call(
    tx: AsyncTx,
    current: Tree,
    parent: Tree,
    round_value: Tree,
    assistant: AgentAssistantMessage,
    snapshot: AgentProviderRequestSnapshot,
    rows: list[Tree],
    entries: dict[int, EntryRecord] | None,
) -> AgentToolCall | None:
    for call, slot in zip(assistant.tool_calls, round_value["slots"], strict=True):
        if slot.get("taskId") == current["id"]:
            flagged = slot.get("unoffered") is True
            if (
                current["input"]
                != model_input(
                    round_value["assistant"], call.provider_correlation_id, flagged
                )
                or snapshot.authorizes(call.tool_name) is flagged
            ):
                return None
            return call
        if beside(slot, rows):
            continue
        # An earlier call that ended must have its result (call order).
        await result(tx, parent, round_value["assistant"], call, slot, rows, entries)
    return None


def beside(slot: Tree, rows: list[Tree]) -> bool:
    """An earlier call of the round whose task has not settled: it runs
    beside a later one (DE25e), so its missing result does not hold that
    call, nor does one that ended without a result. An earlier call with
    another outcome (``completing`` or ``terminal``) still needs its valid
    result."""
    task_id = slot.get("taskId")
    if task_id is None:
        return False
    row = next((r for r in rows if r["id"] == task_id), None)
    return row is not None and (
        row["state"]["status"] in UNSETTLED or ended_without_result(slot, rows)
    )


def ended_without_result(slot: Tree, rows: list[Tree]) -> bool:
    """A call whose task the scheduler ended without a result (a phase
    raised, or its definition is gone). Nothing will write one any more, so
    the round does not wait for it: the generation writes the call's error
    result when it closes the round."""
    task_id = slot.get("taskId")
    row = next((r for r in rows if r["id"] == task_id), None)
    if row is None or row["state"]["status"] != "terminal":
        return False
    outcome = row["state"]["outcome"]
    return outcome["status"] in ("faulted", "orphaned") and "result" not in outcome


UNSETTLED = ("pending", "running", "waiting", "sleeping")


@dataclass(frozen=True, slots=True)
class NestedCall:
    """A nested call's validated relation to its calling tool task (DE24b)."""

    parent: Tree
    call: AgentToolCall
    has_descendants: bool = False


def nested_child(row: Tree, owner: int) -> bool:
    """``row`` is a nested call the tool task ``owner`` made."""
    return (
        is_nested(row)
        and row.get("owner") == owner
        and row["input"].get("parent") == owner
        and tool_row(row)
    )


def _foreign_work(
    current: Tree, rows: list[Tree], conversations: list[Tree], *, nested: bool
) -> bool:
    """Live owned tasks other than the tool task's own nested calls: a tool
    task never owns them. A model call's task owns the conversations its
    call created (DE31d); a nested call owns none yet, since its caller
    ends it directly (``end_nested``). A tool of a child run, in a
    conversation a task owns, is not foreign for that (DE31c)."""
    return any(
        r.get("owner") == current["id"]
        and r["state"]["status"] in LIVE
        and not nested_child(r, current["id"])
        for r in rows
    ) or (
        nested
        and any(
            c.get("owner", {}).get("taskId") == current["id"] for c in conversations
        )
    )


def _descendants(current: Tree, rows: list[Tree]) -> bool:
    """Owned work an interrupted ending must not leave behind: anything but
    the task's terminal nested calls."""
    return any(
        r.get("owner") == current["id"]
        and not (nested_child(r, current["id"]) and r["state"]["status"] == "terminal")
        for r in rows
    )


def _runnable(state: Tree) -> bool:
    """A tool call that may run now or once it wakes."""
    phase = checkpoint(state["checkpoint"])["phase"]
    if state["status"] == "waiting":
        return bool(phase == "parked")
    return state["status"] in ("pending", "running", "sleeping") and phase != "blocked"


def _runs(parent: Tree, current: Tree) -> bool:
    return bool(
        parent["kind"] == TOOL_NAME
        and parent["conversationId"] == current["conversationId"]
        and parent["state"]["status"] == "running"
    )


def nested_parent(current: Tree, parent: Tree | None) -> bool:
    """A nested call of a parked caller, which runs on its own
    (``released_work``)."""
    from .released_work import parked_call

    return (
        parent is not None
        and nested_child(current, parent["id"])
        and parent["conversationId"] == current["conversationId"]
        and parked_call(parent)
    )


def nested_agent_call(row: Tree) -> AgentToolCall:
    """The call of a nested task, under the name of the tool it runs."""
    from .pending_tools import called_name

    call = row["input"]["call"]
    return AgentToolCall(
        call["id"],
        called_name(row),
        ProductContent(
            json.dumps(call["arguments"], ensure_ascii=False, separators=(",", ":"))
        ),
    )


def nested_call(
    current: Tree, rows: list[Tree], conversations: list[Tree]
) -> NestedCall | None:
    """A runnable nested call: owned by the live tool task that made it, in
    its conversation, with no owned work but its own nested calls."""
    if not tool_row(current):
        return None
    try:
        value = nested_tool_input(current["input"])
        if current["abortRequested"] or current.get("owner") != value["parent"]:
            return None
        if _foreign_work(current, rows, conversations, nested=True):
            return None
        parent = next((r for r in rows if r["id"] == current["owner"]), None)
        if parent is None or not (
            # While its caller runs or is parked: after a restart the caller
            # decides first whether it reattaches or abandons its calls (DE24c).
            nested_parent(current, parent) or _runs(parent, current)
        ):
            return None
        if not _runnable(current["state"]):
            return None
        return NestedCall(
            parent, nested_agent_call(current), _descendants(current, rows)
        )
    except (ValueError, TypeError, KeyError, IndexError):
        return None


def model_parent(current: Tree, parent: Tree | None) -> bool:
    """Indexed preconditions shared by host wake and the full round check."""
    return (
        parent is not None
        and tool_row(current)
        and current.get("owner") == parent["id"]
        and parent["conversationId"] == current["conversationId"]
        and generation_row(parent)
        and not parent["abortRequested"]
        and "owner" not in parent
        and parent["state"]["status"] == "waiting"
        and parent["state"]["policy"] == "allSettled"
        and current["id"] in parent["state"]["on"]
    )


async def model_call(
    tx: AsyncTx,
    current: Tree,
    rows: list[Tree],
    conversations: list[Tree],
    entries: dict[int, EntryRecord] | None = None,
) -> ModelCall | None:
    if not tool_row(current) or "owner" not in current:
        return None
    try:
        tool_input(current["input"])
        if current["abortRequested"]:
            return None
        # Its own nested calls are the only work a tool task may own (DE24b).
        if _foreign_work(current, rows, conversations, nested=False):
            return None
        parent = next((r for r in rows if r["id"] == current["owner"]), None)
        if parent is None or not model_parent(current, parent):
            return None
        round_value, assistant, snapshot = await round_context(tx, parent, entries)
        if not _parent_leaf_round(parent, round_value, rows, conversations):
            return None
        call = await _ordered_call(
            tx, current, parent, round_value, assistant, snapshot, rows, entries
        )
        if call is None:
            return None
        if not _runnable(current["state"]):
            return None
        return ModelCall(
            parent,
            call,
            snapshot,
            round_value,
            _descendants(current, rows),
        )
    except (ValueError, TypeError, KeyError, IndexError):
        return None


async def reconcile(
    tx: AsyncTx,
    rows: list[Tree],
    entries: dict[int, EntryRecord],
    conversations: list[Tree],
) -> list[Tree]:
    rows = overlay(rows, tx)
    for parent in tuple(rows):
        if (
            not generation_row(parent)
            or parent["abortRequested"]
            or parent["state"]["status"] != "waiting"
        ):
            continue
        try:
            value, assistant, _ = await round_context(tx, parent, entries)
            if not _parent_leaf_round(parent, value, rows, conversations):
                continue
            for call, slot in zip(assistant.tool_calls, value["slots"], strict=True):
                if not started(slot):
                    break
                if ended_without_result(slot, rows):
                    owned_child(parent, value["assistant"], call, slot, rows)
                    continue
                await result(tx, parent, value["assistant"], call, slot, rows, entries)
        except (ValueError, TypeError, KeyError, IndexError):
            continue
        tx.set_task(
            {
                **parent,
                "state": {
                    "status": "pending",
                    "checkpoint": parent["state"]["checkpoint"],
                },
            }
        )
        rows = overlay(rows, tx)
    return rows


def _dependency_ids(value: object, by_id: dict[int, Tree]) -> set[int]:
    if (
        type(value) is not dict
        or type(value.get("assistant")) is not int
        or type(value.get("slots")) is not list
    ):
        return set()
    ids = {value["assistant"]}
    for slot in value["slots"]:
        if type(slot) is not dict:
            continue
        if type(slot.get("entryId")) is int:
            ids.add(slot["entryId"])
        child = by_id.get(slot["taskId"]) if type(slot.get("taskId")) is int else None
        if child is not None and child["state"]["status"] == "terminal":
            output = child["state"]["outcome"].get("result")
            if type(output) is dict and type(output.get("entryId")) is int:
                ids.add(output["entryId"])
    return ids


async def capture_entries(tx: AsyncTx, rows: list[Tree]) -> dict[int, EntryRecord]:
    """Read graph dependencies before writes; overlays supply entries created later."""
    from .generation import ROUND_DOC

    ids: set[int] = set()
    by_id = {row["id"]: row for row in rows}
    for parent in rows:
        if not _needs_entries(parent):
            continue
        value = (await tx.doc(ROUND_DOC, task_id=parent["id"])).snapshot().thaw()
        ids.update(_dependency_ids(value, by_id))
    result = {}
    for id in ids:
        found = await tx.entry(id)
        if found is not None:
            result[id] = found
    return result


def _needs_entries(parent: Tree) -> bool:
    state = parent["state"]
    return (
        generation_row(parent)
        and state["status"] in ("pending", "running", "waiting")
        and type(state["checkpoint"]) is dict
        and state["checkpoint"].get("phase") == "tools"
    )


def _parent_leaf_round(
    parent: Tree, value: Tree, rows: list[Tree], conversations: list[Tree]
) -> bool:
    return (
        "owner" not in parent
        and not any(
            r.get("owner") == parent["id"]
            and r["state"]["status"] in LIVE
            and r["id"] not in value["tools"]
            for r in rows
        )
        # A child run's generation, in a conversation a task owns, has a
        # leaf round like any other (DE31c); owning a conversation refuses.
        and not any(
            c.get("owner", {}).get("taskId") == parent["id"] for c in conversations
        )
    )
