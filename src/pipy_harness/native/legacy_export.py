"""Export a migrated store's new durable writes to its native tree (DE41).

Reverse migration after new writes needs the native tree to hold them. The
export is the frozen tree's exact bytes followed by one native message
record per durable entry after the seed, in entry order, each chained to the
one before it and the first to the frozen leaf. A record's ID is
``durable-<entry ID>``, so the durable entry stays addressable.

Only what the native format represents is exported: a quiet store (no live
task, no queued or placed input, no conversation besides the header's, no
host document) whose
entries after the proven seed are plain transcript messages. A terminal
``!`` line (DE44zl) exports as the user message the ordinary loop records
for it; a ``!!`` line's or an RPC ``bash`` display-only ``bashExecution``
record exports nothing, as the ordinary loop records neither. The result is
proven before it is used: every exported record must decode back to its
durable message unchanged (turn metadata included), and the ordinary loop's
request after reopening the exported tree must equal durable preparation of
the same entries, as the seed proof requires for the imported history.
Anything else refuses with a fixed reason and nothing is written.

The functions read through the ``Storage`` interface only, so Memory and
SQLite stores export alike; selecting the export is SQLite only
(``session_migration.reverse_migration``).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from typing import Any

from pipy_harness.durable_product_host import HOST_PREFIX
from pipy_harness.native.agent.content import NO_STRUCTURED_CONTENT
from pipy_harness.native.agent.messages import (
    AgentAssistantMessage,
    AgentSystemMessage,
    AgentToolResultMessage,
    AgentUserMessage,
)
from pipy_harness.native.agent.request import AgentProviderRequestSnapshot
from pipy_harness.native.durable.canonical_codec import decode_canonical
from pipy_harness.native.durable.codec import OwnedJson
from pipy_harness.native.durable.generation import (
    GenerationError,
    context_request,
    message_entry,
)
from pipy_harness.native.durable.legacy_import import SEED_KIND, read_import
from pipy_harness.native.durable.records import EntryRecord
from pipy_harness.native.durable.storage import (
    ConversationQuery,
    Cursor,
    DocumentQuery,
    EntryQuery,
    Page,
    Storage,
    SubmissionQuery,
    TaskQuery,
)
from pipy_harness.native.legacy_seed import (
    PROBE,
    SeedRefused,
    canonical_view,
    open_call,
    ordinary_request,
    seed_draft,
)
from pipy_harness.native.local_shell_record import (
    BASH_EXECUTION_KIND,
    bash_execution_fields,
    shell_line_record,
)
from pipy_harness.native.session_tree import (
    MessageEntry,
    NativeSessionTree,
    _decode_file_entries_strict,
    _entry_to_json,
    _now_iso,
)

Tree = dict[str, Any]

EXPORT_ID_PREFIX = "durable-"
"""Exported records are named after their durable entry: ``durable-<id>``."""

UNREADABLE = "its imported history cannot be read"
NOT_SEEDED = "it has writes but no seeded history"
SEED = "its seed does not match the frozen tree"
LIVE = "it has live tasks or input that is not answered yet"
NESTED = "it has a conversation besides the session's"
HOST_STATE = "it has host documents, which a native session cannot hold"
UNREPRESENTABLE = "an entry has no native session form"
LOSSY = "a message has no lossless native session form"
OPEN_CALL = "its history ends with a tool call that has no result"
DIFFERENT = "the exported tree would send another request"

_KINDS: Mapping[str, type] = {
    "pi.user": AgentUserMessage,
    "pi.assistant": AgentAssistantMessage,
    "pi.tool-result": AgentToolResultMessage,
    "pi.system": AgentSystemMessage,
}
_ENTRY_FIELDS = frozenset({"id", "conversationId", "kind", "model", "data", "byTaskId"})
# The provenance a finished task writes beside its message: a generation's
# provider receipt and request, a tool's receipt or full output. The native
# format has no place for it; it stays in the store, which is kept. Any other
# ``data`` (or provenance on an entry no task wrote) refuses.
_PROVENANCE: Mapping[str, frozenset[str]] = {
    "pi.assistant": frozenset({"receipt", "request", "intermediate"}),
    "pi.tool-result": frozenset(
        {
            "nativeToolReceipt",
            "nativeToolOutput",
            "nativeVerifiedFailure",
            "call",
            "key",
        }
    ),
}


class ExportRefused(Exception):
    """The store's writes cannot be exported losslessly; ``reason`` says why."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class Export:
    """The exported tree's bytes and the number of records it adds."""

    raw: bytes
    entries: int

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.raw).hexdigest()


def _all(fetch: Callable[[Cursor | None], Page[Any]]) -> list[Any]:
    found: list[Any] = []
    cursor = None
    while True:
        page = fetch(cursor)
        found.extend(page.items)
        cursor = page.next
        if cursor is None:
            return found


def frozen_history(storage: Storage) -> bytes:
    """The imported tree's bytes; they must match the import record."""
    try:
        record, lines = read_import(storage)
        data = "\n".join([record["header"], *(line for _, line in lines), ""]).encode()
    except Exception:  # noqa: BLE001 - damage of any kind refuses, payload-free
        raise ExportRefused(UNREADABLE) from None
    if (
        record.get("size") != len(data)
        or record.get("sha256") != hashlib.sha256(data).hexdigest()
    ):
        raise ExportRefused(UNREADABLE)
    return data


def _require_quiet(storage: Storage, conversation: int) -> None:
    """No live task, no unanswered input and no other conversation."""
    tasks = _all(lambda c: storage.scan_tasks(TaskQuery({}), 128, c))
    if any(task.to_tree()["state"]["status"] != "terminal" for task in tasks):
        raise ExportRefused(LIVE)
    for status in ("queued", "placed"):
        if storage.scan_submissions(SubmissionQuery({"status": status}), 1).items:
            raise ExportRefused(LIVE)
    conversations = _all(
        lambda c: storage.scan_conversations(ConversationQuery({}), 128, c)
    )
    if [record.id for record in conversations] != [conversation]:
        raise ExportRefused(NESTED)
    # A host commit's documents (DE43e) are application state; the runtime's
    # own conversation and task documents are bookkeeping of finished work.
    scopes: list[Tree] = [
        {"kind": "session"},
        {"kind": "conversation", "conversationId": conversation},
    ]
    for scope in scopes:
        query = DocumentQuery({"scope": scope, "at": "current"})

        def fetch(cursor: Cursor | None, q: DocumentQuery = query) -> Page[Any]:
            return storage.scan_documents(q, 128, cursor)

        if any(
            str(row.to_tree()["kind"]).startswith(HOST_PREFIX) for row in _all(fetch)
        ):
            raise ExportRefused(HOST_STATE)


def _unrecorded(row: Tree) -> bool:
    """A display-only ``bashExecution`` record (a ``!!`` line, an RPC
    ``bash``): the ordinary loop keeps neither in its tree (DE44zl)."""
    return (
        row.get("kind") == BASH_EXECUTION_KIND
        and set(row) == {"id", "conversationId", "kind", "data"}
        and bash_execution_fields(BASH_EXECUTION_KIND, row["data"]) is not None
    )


def _message(row: Tree) -> Any:
    """The one transcript message of a plain message entry, or a refusal."""
    try:
        if shell_line_record(row) is not None:
            # A ``!`` line (DE44zl): its model is the ordinary user message.
            return decode_canonical(row["model"][0])
    except ValueError:
        raise ExportRefused(UNREPRESENTABLE) from None
    if not set(row) <= _ENTRY_FIELDS or row.get("kind") not in _KINDS:
        raise ExportRefused(UNREPRESENTABLE)
    if "data" in row and (
        "byTaskId" not in row
        or type(row["data"]) is not dict
        or not set(row["data"]) <= _PROVENANCE.get(row["kind"], frozenset())
    ):
        raise ExportRefused(UNREPRESENTABLE)
    model = row.get("model")
    if type(model) is not list or len(model) != 1:
        raise ExportRefused(UNREPRESENTABLE)
    try:
        message = decode_canonical(model[0])
    except Exception:  # noqa: BLE001 - an undecodable model refuses
        raise ExportRefused(UNREPRESENTABLE) from None
    if type(message) is not _KINDS[row["kind"]]:
        raise ExportRefused(UNREPRESENTABLE)
    return message


def _seed_rows(storage: Storage, value: Tree) -> list[EntryRecord]:
    """The conversation's entries; the first must be the proven seed."""
    cid = value["conversation"]
    rows: list[EntryRecord] = sorted(
        _all(
            lambda c: storage.scan_entries(EntryQuery({"conversationId": cid}), 128, c)
        ),
        key=lambda entry: entry.id,
    )
    seed_id = value.get("legacy_seed")
    if seed_id is None or not rows:
        raise ExportRefused(NOT_SEEDED)
    seed = rows[0].to_tree()
    try:
        # The request the seed sends with the rows after it is proven by
        # ``_prove`` under the store's current catalog (DE44r).
        proven, _context = seed_draft(storage)
    except SeedRefused:
        raise ExportRefused(SEED) from None
    if (
        rows[0].id != seed_id
        or seed.get("kind") != SEED_KIND
        or set(seed) - {"id", "conversationId"} != set(proven)
        or OwnedJson({k: seed[k] for k in proven}) != OwnedJson(proven)
    ):
        raise ExportRefused(SEED)
    return rows


def export_store(
    storage: Storage,
    value: Tree,
    frozen: bytes,
    timestamps: Mapping[str, str] | None = None,
) -> Export:
    """Export the store's writes after its seed onto ``frozen``, proven.

    ``value`` is the store's product header and ``frozen`` the imported
    tree's bytes (:func:`frozen_history`). ``timestamps`` keeps the record
    times of an earlier, interrupted export, so repeating it gives the same
    bytes. Raises :class:`ExportRefused`.
    """
    _require_quiet(storage, value["conversation"])
    rows = _seed_rows(storage, value)
    from pipy_harness.native.durable.verified_settlement import check_visible_results

    try:
        check_visible_results(storage, rows)
    except (ValueError, KeyError, TypeError, IndexError):
        raise ExportRefused(UNREPRESENTABLE) from None
    try:
        frozen_tree = _strict_tree(frozen)
    except Exception:  # noqa: BLE001 - the seed proof read it already
        raise ExportRefused(UNREADABLE) from None
    parent = frozen_tree.leaf_id
    lines: list[str] = []
    messages: dict[str, Any] = {}
    for row in rows[1:]:
        if _unrecorded(row.to_tree()):
            continue
        message = _native(_message(row.to_tree()))
        entry_id = f"{EXPORT_ID_PREFIX}{row.id}"
        if entry_id in frozen_tree.by_id:
            raise ExportRefused(UNREPRESENTABLE)
        stamp = (timestamps or {}).get(entry_id) or _now_iso()
        entry = MessageEntry(entry_id, parent, stamp, message)
        try:
            lines.append(json.dumps(_entry_to_json(entry)))
        except (TypeError, ValueError):
            raise ExportRefused(LOSSY) from None
        messages[entry_id] = message
        parent = entry_id
    raw = frozen + "".join(line + "\n" for line in lines).encode()
    _prove(raw, messages, rows, value)
    return Export(raw, len(lines))


def _native(message: Any) -> Any:
    """``message`` as the native session file holds it: a tool result
    without its structured content (Pi keeps ``structuredContent`` on the
    tool result and leaves it out of the message it stores; every MCP
    result carries one, DE44l). It is never sent to a provider, so the
    request proof is unchanged."""
    if (
        isinstance(message, AgentToolResultMessage)
        and message.structured_content is not NO_STRUCTURED_CONTENT
    ):
        return replace(message, structured_content=NO_STRUCTURED_CONTENT)
    return message


def _strict_tree(raw: bytes) -> NativeSessionTree:
    header, entries = _decode_file_entries_strict(raw.decode("utf-8"))
    tree = NativeSessionTree(header=header, path=None, persist=False)
    tree._load_entries(entries)
    return tree


def _prove(
    raw: bytes, messages: Mapping[str, Any], rows: list[EntryRecord], value: Tree
) -> None:
    """Every record decodes unchanged and the ordinary request is the durable."""
    try:
        tree = _strict_tree(raw)
    except Exception:  # noqa: BLE001 - a record the strict reader refuses
        raise ExportRefused(LOSSY) from None
    for entry_id, message in messages.items():
        found = tree.by_id.get(entry_id)
        # ``repr`` also compares the turn metadata equality ignores.
        if (
            type(found) is not MessageEntry
            or found.message != message
            or repr(found.message) != repr(message)
        ):
            raise ExportRefused(LOSSY)
    try:
        context = tree.build_coding_context()
    except Exception:  # noqa: BLE001 - e.g. a summary too long to project
        raise ExportRefused(DIFFERENT) from None
    if open_call(context.messages):
        raise ExportRefused(OPEN_CALL)
    template = decode_canonical(value["template"])
    assert type(template) is AgentProviderRequestSnapshot
    probe = EntryRecord(
        {
            **message_entry(PROBE),
            "id": rows[-1].id + 1,
            "conversationId": value["conversation"],
        }
    )
    try:
        durable = context_request(template.request, (*rows, probe))
    except GenerationError:
        raise ExportRefused(DIFFERENT) from None
    # DE44r: an agent's request hides every declaration and removal of a
    # tool the catalog does not offer (``generation_agent.project_history``);
    # the native tree keeps them, and a provider with native tool changes
    # sends them. So every name an anchor declares or removes must be
    # offered.
    offered = {tool.name for tool in durable.available_tools}
    if any(
        name not in offered
        for anchor in durable.system_messages
        for name in (
            *(tool.name for tool in anchor.message.tools_added),
            *anchor.message.tools_removed,
        )
    ):
        raise ExportRefused(DIFFERENT)
    # The durable request keeps structured content the native form leaves
    # out (``_native``); no provider is sent it.
    durable = replace(durable, messages=tuple(map(_native, durable.messages)))
    expected = ordinary_request(context, PROBE, template.request)
    if OwnedJson(canonical_view(durable)) != OwnedJson(canonical_view(expected)):
        raise ExportRefused(DIFFERENT)


def earlier_export(current: bytes, frozen: bytes) -> dict[str, str] | None:
    """Record times of an interrupted export after ``frozen``, else ``None``.

    The tail must be newline-terminated JSON records named like exported
    ones; whether it is exactly a prefix of the export is checked by the
    caller against the new export's bytes.
    """
    if not current.startswith(frozen):
        return None
    times: dict[str, str] = {}
    tail = current[len(frozen) :]
    if tail and not tail.endswith(b"\n"):
        return None
    for line in tail.splitlines():
        try:
            body = json.loads(line)
        except ValueError:
            return None
        if (
            type(body) is not dict
            or type(body.get("id")) is not str
            or not body["id"].startswith(EXPORT_ID_PREFIX)
            or type(body.get("timestamp")) is not str
        ):
            return None
        times[body["id"]] = body["timestamp"]
    return times


__all__ = [
    "EXPORT_ID_PREFIX",
    "Export",
    "ExportRefused",
    "earlier_export",
    "export_store",
    "frozen_history",
]
