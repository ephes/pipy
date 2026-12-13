"""RPC ``get_tree`` and ``get_entries`` on the ordinary durable route (DE44q).

Pi's ``get_tree`` answers ``{tree, leafId}``: the session's entries as
``SessionTreeNode`` objects (``entry``, ``children``), ``get_entries``
``{entries, leafId}`` after an optional ``since`` entry. A durable session
is one linear branch: its entries are the records ``get_messages`` lists,
in that order, each a ``message`` entry whose parent is the record before
it. An entry's ID is the durable entry ID that holds the record, the ID
``fork`` takes (an entry holding several records numbers the later ones
``<id>:<n>``); a migrated store's imported branch, which has no entry per
message, is numbered ``imported-<n>``. Durable entries record no wall-clock
time (Pi durable's ``EntryRecord`` neither), so every ``timestamp`` is the
Unix epoch, which keeps Pi's shape.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any

from pipy_harness.durable_rpc import listed_entries
from pipy_harness.native.agent.messages import AgentTranscriptMessage
from pipy_harness.native.automation.serialize import serialize_message
from pipy_harness.native.durable.completed_values import CompletedSnapshot
from pipy_harness.native.durable.custom_messages import (
    CustomEntryRecord,
    CustomMessageRecord,
)
from pipy_harness.native.durable.storage import Storage
from pipy_harness.native.legacy_seed import child_rows

EPOCH = "1970-01-01T00:00:00.000Z"


def imported_ids(
    storage: Storage, value: dict[str, Any], cid: int, count: int
) -> list[str]:
    """The IDs of the ``count`` imported records: a child's listed rows are
    entries; a migrated branch is numbered."""
    if "parent_session" in value:
        ids = [str(key) for key, _ in child_rows(storage, cid)]
        if len(ids) == count:
            return ids
    return [f"imported-{index}" for index in range(1, count + 1)]


def tree_entries(
    imported: Iterable[tuple[str, AgentTranscriptMessage]],
    snapshot: CompletedSnapshot,
) -> list[dict[str, Any]]:
    """The session's entries in Pi's ``SessionEntry`` shape, oldest first."""
    listed: list[
        tuple[str, dict[str, Any] | CustomEntryRecord, CustomMessageRecord | None]
    ] = [(key, serialize_message(message), None) for key, message in imported]
    listed.extend(
        (str(key), record, custom) for key, record, custom in listed_entries(snapshot)
    )
    shown: list[dict[str, Any]] = []
    seen: set[str] = set()
    parent: str | None = None
    for key, record, custom in listed:
        unique, count = key, 1
        while unique in seen:
            count += 1
            unique = f"{key}:{count}"
        seen.add(unique)
        entry: dict[str, Any] = {
            "type": "message",
            "id": unique,
            "parentId": parent,
            "timestamp": EPOCH,
        }
        if isinstance(record, CustomEntryRecord):
            # Pi's ``CustomEntry`` (DE44zi: a command's ``ctx.append_entry``).
            entry["type"] = "custom"
            entry["customType"] = record.custom_type
            if record.data is not None:
                entry["data"] = record.data
        elif custom is None:
            entry["message"] = record
        else:
            # Pi's ``CustomMessageEntry`` (DE44zf).
            entry["type"] = "custom_message"
            entry.update(
                customType=custom.custom_type,
                content=custom.content,
                display=custom.display,
                details=custom.details,
            )
        shown.append(entry)
        parent = unique
    return shown


def tree_line(cid: Any, rows: Sequence[dict[str, Any]]) -> str:
    """The ``get_tree`` response line, encoded without recursion: a linear
    session nests one level per entry (as ``_encode_session_tree``)."""
    from pipy_harness.native.automation.rpc import _dumps

    tree = (
        "["
        + "".join('{"entry":' + _dumps(row) + ',"children":[' for row in rows)
        + "]}" * len(rows)
        + "]"
    )
    head: dict[str, Any] = {"type": "response", "command": "get_tree", "success": True}
    if cid is not None:
        head = {"id": cid, **head}
    return (
        _dumps(head)[:-1]
        + ',"data":{"tree":'
        + tree
        + ',"leafId":'
        + _dumps(rows[-1]["id"] if rows else None)
        + "}}"
    )


def since(
    rows: list[dict[str, Any]], command: dict[str, Any]
) -> list[dict[str, Any]] | None:
    """``get_entries``' rows committed after ``since`` when given, in list
    order (``None``: not found). A tool result lands after its call in the
    list, possibly before a record committed earlier (a shell command run
    while the tool ran), so position alone would skip it; Pi's entries are
    appended, so its ``since`` means committed after."""
    if "since" not in command:
        return rows
    cursor = next((row for row in rows if row["id"] == command["since"]), None)
    if cursor is None:
        return None
    after = _commit(cursor["id"])
    return [row for row in rows if _commit(row["id"]) > after]


def leaf(rows: Sequence[dict[str, Any]]) -> str | None:
    """``get_entries``' ``leafId``: the newest committed row, the cursor
    ``since`` advances from (the last listed row unless a tool result
    committed after a shell record listed after it). ``get_tree``'s
    ``leafId`` is the end of the listed branch, which its parent links
    walk."""
    return max((row["id"] for row in rows), key=_commit, default=None)


def _commit(key: str) -> tuple[int, int]:
    """A row's commit position: its entry ID and its place in that entry;
    an imported record (``imported-<n>``) precedes every entry."""
    if key.startswith("imported-"):
        return 0, int(key.removeprefix("imported-"))
    entry, _, place = key.partition(":")
    return int(entry), int(place or 1)
