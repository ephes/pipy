"""Finite, noninvoking recovery decisions over committed model-tool authority."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any, Literal, cast

from pipy_harness.native.agent.messages import AgentToolCall
from pipy_harness.native.agent.request import AgentProviderRequestSnapshot

from .canonical_codec import _schema_lists, decode_canonical, encode_canonical
from .codec import OwnedJson
from .generation_tasks import is_nested, tool_row
from .pending_tools import result_name
from .records import safe_integer
from .tool_progress_values import initial_progress, progress
from .tool_values import (
    checkpoint,
    declares_alike,
    match_result,
    receipt,
    refuse,
    same_mode,
)

Tree = dict[str, Any]


def counter(value: object) -> int:
    number = safe_integer(value, positive=False)
    if number < 0:
        refuse()
    return number


@dataclass(frozen=True, slots=True)
class Recovery:
    disposition: Literal["replay", "interrupted", "settle"]
    saved: OwnedJson | None
    retained: OwnedJson | None
    restarts: int | None


def classify(
    row: Tree,
    call: AgentToolCall,
    snapshot: AgentProviderRequestSnapshot | None,
    current: Tree,
    raw_receipt: object,
    raw_progress: object,
    saved: Tree | None = None,
) -> Recovery:
    """Graph ownership is proved by the caller on its existing Session line.

    Historical blocked states never enter this classifier. Receipt presence is
    checked before synthesizing output or considering current invocation power.
    A nested call (DE24b) has no request ``snapshot``: it is checked against
    the current registration alone, as Pi resolves it among callable tools.
    """
    frame = checkpoint(row["state"]["checkpoint"])
    if (
        not tool_row(row)
        or row["state"]["status"] not in ("pending", "running")
        or frame["phase"] not in ("execute", "settle")
        or row["abortRequested"]
        or row["background"]
        # A nested call its caller flagged still recovers: the calls of a
        # parked caller go on (``released_work.keeps_children``). One to
        # abandon has its mark by then, from the first reservation pass or
        # from its marked caller.
        or (row.get("abandonOnRestart") and not is_nested(row))
    ):
        refuse()
    final = frame.get("intent")
    key = frame["key"] if final is None else final["key"]
    if type(raw_receipt) is not dict or raw_receipt:
        saved, outcome = receipt(raw_receipt)
        if (
            saved["call"] != row["input"]
            or saved["key"] != key
            or final is not None
            and OwnedJson(saved["intent"]) != OwnedJson(final)
        ):
            refuse()
        if is_nested(row):
            # A settle checkpoint has no intent to name a late tool.
            name = result_name(row["input"], outcome.result.tool_name)
            call = replace(call, tool_name=name)
        match_result(outcome.result, call)
        return Recovery("settle", OwnedJson(saved), None, None)
    if final is None:
        refuse()
    restarts = counter(row["restarts"]) if "restarts" in row else None
    if snapshot is None:
        return _nested(row, call, current, final, key, raw_progress, restarts)
    offered = next(
        (
            tool
            for tool in snapshot.request.available_tools
            if tool.name == call.tool_name
        ),
        None,
    )
    registration = current["tools"].get(call.tool_name)
    if (
        offered is None
        or not snapshot.authorizes(call.tool_name)
        or final["call"] != row["input"]
        or final["workspace"] != str(snapshot.request.cwd)
        or current["family"] != "model_tool"
        or current["workspace"] != final["workspace"]
        # The run's ``saved`` support row (its requests were presented) or
        # the live one (DE44zj); replay is decided by the live one alone.
        or not same_mode(
            final["definition"]["schema_mode"], offered, saved, registration
        )
        or OwnedJson(final["definition"]["schema"])
        != OwnedJson(
            _schema_lists(decode_canonical(encode_canonical(offered.input_schema)))
        )
    ):
        refuse()
    retained = (
        progress(raw_progress)
        if type(raw_progress) is not dict or raw_progress
        else initial_progress(row["input"], key, attempts=None, restarts=None)
    )
    value = cast(Tree, retained.thaw())
    if value["call"] != row["input"] or value["key"] != key:
        refuse()
    if value["attempts"] is not None:
        counter(value["attempts"])
    replay = (
        registration is not None
        and registration["supported"]
        and current["workspace"] == final["workspace"]
        and OwnedJson(registration["descriptor"]) == OwnedJson(final["definition"])
        and declares_alike(offered, registration)
        and final["definition"]["replay"] == "safe"
    )
    return Recovery("replay" if replay else "interrupted", None, retained, restarts)


def _ordered(
    row: Tree,
    parent: Tree,
    value: Tree,
    assistant: Any,
    rows: list[Tree],
    entries: Any,
) -> Any:
    """The call of ``row`` in its round; every earlier call that ended has
    its valid result (a live one runs beside it, DE25e)."""
    from .tool_graph import beside, child_result_id, result_value

    for call, slot in zip(assistant.tool_calls, value["slots"], strict=True):
        if slot.get("taskId") == row["id"]:
            return call
        if beside(slot, rows):
            continue
        id = slot.get("entryId")
        if id is None:
            id = child_result_id(parent, value["assistant"], call, slot, rows, entries)
        if id not in entries:
            refuse()
        result_value(entries[id], parent, value["assistant"], call, slot)
    refuse()


def committed(
    storage: Any,
    row: Tree,
    current: Tree,
    saved_row: Callable[[str], Tree | None] | None = None,
) -> Recovery:
    """Read-only counterpart of TaskTx.model_tool_call; no document seeding.
    ``saved_row``: the run's saved support row of a tool, by name (DE44zj)."""
    from .inspection_read import (
        conversations,
        peek_document,
        round_facts,
        tasks,
    )
    from .tool_execution import PROGRESS_DOC, RECEIPT_DOC
    from .tool_graph import _parent_leaf_round, nested_child
    from .verified_failure import REFERENCE

    if REFERENCE in row.get("memos", {}) or "failure" in row["state"]["checkpoint"]:
        from .verified_settlement import pending

        pending(storage, row)
        return Recovery("settle", None, None, None)
    rows = tasks(storage)
    parent = next((r for r in rows if r["id"] == row.get("owner")), None)
    if is_nested(row):
        return _committed_nested(storage, row, parent, rows, current)
    if parent is None or parent["state"]["status"] != "waiting":
        refuse()
    doc, assistant, snapshot, entries = round_facts(storage, parent, rows)
    value = doc["value"]
    owners = conversations(storage)
    if (
        not _parent_leaf_round(parent, value, rows, owners)
        # Its own nested calls, live or ended, are the only work it may own:
        # recovery reattaches to or ends them (DE24c, DE25d). A conversation
        # it created is no such work (DE31d, ``tool_graph._foreign_work``).
        or any(
            r.get("owner") == row["id"] and not nested_child(r, row["id"]) for r in rows
        )
    ):
        refuse()
    selected = _ordered(row, parent, value, assistant, rows, entries)
    saved = peek_document(storage, RECEIPT_DOC, row["conversationId"], row["id"])
    raw_saved = {} if saved is None else saved["value"]
    retained = (
        peek_document(storage, PROGRESS_DOC, row["conversationId"], row["id"])
        if type(raw_saved) is dict and not raw_saved
        else None
    )
    return classify(
        row,
        selected,
        snapshot,
        current,
        raw_saved,
        {} if retained is None else retained["value"],
        None if saved_row is None else saved_row(selected.tool_name),
    )


def _nested(
    row: Tree,
    call: AgentToolCall,
    current: Tree,
    final: Tree,
    key: str,
    raw_progress: object,
    restarts: int | None,
) -> Recovery:
    if (
        final["call"] != row["input"]
        or current["family"] != "model_tool"
        or current["workspace"] != final["workspace"]
    ):
        refuse()
    retained = (
        progress(raw_progress)
        if type(raw_progress) is not dict or raw_progress
        else initial_progress(row["input"], key, attempts=None, restarts=None)
    )
    value = cast(Tree, retained.thaw())
    if value["call"] != row["input"] or value["key"] != key:
        refuse()
    if value["attempts"] is not None:
        counter(value["attempts"])
    registration = current["tools"].get(call.tool_name)
    replay = (
        registration is not None
        and registration["supported"]
        and OwnedJson(registration["descriptor"]) == OwnedJson(final["definition"])
        and final["definition"]["replay"] == "safe"
    )
    return Recovery("replay" if replay else "interrupted", None, retained, restarts)


def _committed_nested(
    storage: Any, row: Tree, parent: Tree | None, rows: list[Tree], current: Tree
) -> Recovery:
    """Read-only recovery of a nested call (DE25d): owned by the live tool
    task that made it, owning nothing but its own nested calls, and checked
    against the current registration alone, as ``execute`` recovers it."""
    from .inspection_read import conversations, peek_document
    from .tool_execution import PROGRESS_DOC, RECEIPT_DOC
    from .tool_graph import nested_agent_call, nested_child

    if (
        parent is None
        or not tool_row(parent)
        or parent["state"]["status"] == "terminal"
        or not nested_child(row, parent["id"])
        or parent["conversationId"] != row["conversationId"]
        or any(
            r.get("owner") == row["id"] and not nested_child(r, row["id"]) for r in rows
        )
        or any(
            c.get("owner", {}).get("taskId") == row["id"]
            for c in conversations(storage)
        )
    ):
        refuse()
    saved = peek_document(storage, RECEIPT_DOC, row["conversationId"], row["id"])
    raw_saved = {} if saved is None else saved["value"]
    retained = (
        peek_document(storage, PROGRESS_DOC, row["conversationId"], row["id"])
        if type(raw_saved) is dict and not raw_saved
        else None
    )
    return classify(
        row,
        nested_agent_call(row),
        None,
        current,
        raw_saved,
        {} if retained is None else retained["value"],
    )
