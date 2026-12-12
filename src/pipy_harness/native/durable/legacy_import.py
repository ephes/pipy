"""Imported native JSONL history inside a durable product store (DE41).

A staged store holds the product header bound to its final path and the
exact source records as session documents: one import record, one document
per entry in append order and one index from each legacy string ID to its
sequence number. The rows are history only: no task, receipt, usage charge
or pending effect is derived from them.

Once activated, the store's first admission also appends one seed entry of
kind :data:`SEED_KIND` (DE41 seeding): the imported active branch's model
messages as the ordinary loop projects them, and in its data the compaction
summary that the ordinary loop appends to the system prompt.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from .documents import Doc, DocFamily, define_doc, define_doc_family, resolve
from .records import DocumentId
from .recovery_catalog import HEADER
from .session_core import SyncTx
from .storage import (
    Cursor,
    DocumentQuery,
    Page,
    Storage,
)

Tree = dict[str, Any]

IMPORT_VERSION = 1

IMPORT: Doc[Tree] = define_doc(
    "pipy.legacy.import",
    IMPORT_VERSION,
    "session",
    lambda: {},
    checkpoint_when=lambda _value, _ops, _info: False,
)
ENTRY: DocFamily[Tree, Tree] = define_doc_family(
    "pipy.legacy.entry",
    IMPORT_VERSION,
    "session",
    lambda seed: seed,
    checkpoint_when=lambda _value, _ops, _info: False,
)
LEGACY_ID: DocFamily[Tree, Tree] = define_doc_family(
    "pipy.legacy.id",
    IMPORT_VERSION,
    "session",
    lambda seed: seed,
    checkpoint_when=lambda _value, _ops, _info: False,
)


CHILD_KIND = "pipy.child.message"

SEED_KIND = "pipy.legacy.context"
"""The application kind of the entry that seeds imported history (DE41)."""


def legacy_summary(view: Any) -> str:
    """The system prompt suffix of an active seed entry, else ``""``.

    The ordinary loop appends ``"\n\n" + summary`` of the latest compaction
    to its system prompt. A seed carries that summary; it applies while the
    seed entry is active in the derived context ``view``, so a later head
    marker past it ends it like a new compaction ends the old summary. A
    child of such a context (DE44q) carries it on its first copied row
    (``CHILD_KIND``), under the same rule.
    """
    for entry in view.entries:
        tree = entry.to_tree()
        kind = tree.get("kind")
        if kind in (SEED_KIND, CHILD_KIND):
            data = tree.get("data")
            summary = data.get("summary") if type(data) is dict else None
            if kind == SEED_KIND or summary is not None:
                return "\n\n" + summary if type(summary) is str and summary else ""
    return ""


class LegacyImportError(ValueError):
    """The staged history is missing, damaged or does not match its source."""


def write_import(tx: SyncTx, record: Tree, lines: list[tuple[str, str]]) -> None:
    """Write the import record and every ``(legacy_id, raw_line)`` in order."""
    tx.doc(IMPORT).update({**record, "count": len(lines)})
    for seq, (legacy_id, raw) in enumerate(lines, 1):
        tx.doc(ENTRY, key=str(seq), seed={"id": legacy_id, "raw": raw})
        tx.doc(LEGACY_ID, key=legacy_id, seed={"seq": seq})


def _value(storage: Storage, token: Any, key: str | None = None) -> Tree | None:
    _, address = resolve(token) if key is None else resolve(token, key=key)
    found = storage.find_document(address)
    if found is None:
        return None
    stored = storage.document(DocumentId(found.id))
    if stored is None:
        raise LegacyImportError("staged history is damaged")
    tree = stored.to_tree()
    value = tree.get("value")
    # The typed reader refuses another version at the same address too.
    if tree.get("version") != token.version or type(value) is not dict:
        raise LegacyImportError("staged history is damaged")
    return value


def _record_field(raw: str, name: str) -> object:
    try:
        body = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return body.get(name) if type(body) is dict else None


def import_record(storage: Storage) -> Tree | None:
    """Return the import record of a staged store, or ``None`` for a native one."""
    return _value(storage, IMPORT)


def _checked_record(storage: Storage) -> Tree:
    record = import_record(storage)
    if record is None:
        raise LegacyImportError("store has no staged history")
    count = record.get("count")
    if (
        record.get("version") != IMPORT_VERSION
        or type(count) is not int
        or count < 0
        or type(record.get("header")) is not str
        or type(record.get("identity")) is not str
        or _record_field(record["header"], "id") != record["identity"]
    ):
        raise LegacyImportError("staged history is damaged")
    return record


def _checked_row(storage: Storage, seq: int, legacy_id: str | None) -> tuple[str, str]:
    """Return row ``seq`` if its ID, its index entry and its raw ``id`` agree."""
    row = _value(storage, ENTRY, str(seq))
    if row is None or set(row) != {"id", "raw"}:
        raise LegacyImportError("staged history is damaged")
    found, raw = row["id"], row["raw"]
    if type(found) is not str or type(raw) is not str:
        raise LegacyImportError("staged history is damaged")
    index = _value(storage, LEGACY_ID, found)
    if (
        (legacy_id is not None and found != legacy_id)
        or index is None
        or set(index) != {"seq"}
        or type(index["seq"]) is not int
        or index["seq"] != seq
        or _record_field(raw, "id") != found
    ):
        raise LegacyImportError("staged history is damaged")
    return found, raw


def read_import(storage: Storage) -> tuple[Tree, list[tuple[str, str]]]:
    """Read the import record and every staged ``(legacy_id, raw_line)``."""
    record = _checked_record(storage)
    count = record["count"]
    lines = [_checked_row(storage, seq, None) for seq in range(1, count + 1)]
    if _value(storage, ENTRY, str(count + 1)) is not None:
        raise LegacyImportError("staged history is damaged")
    return record, lines


def legacy_entry(storage: Storage, legacy_id: str) -> str | None:
    """Return the raw staged record addressed by its legacy string ID."""
    record = _checked_record(storage)
    index = _value(storage, LEGACY_ID, legacy_id)
    if index is None:
        return None
    seq = index.get("seq")
    if set(index) != {"seq"} or type(seq) is not int or not 1 <= seq <= record["count"]:
        raise LegacyImportError("staged history is damaged")
    return _checked_row(storage, seq, legacy_id)[1]


def _all(fetch: Callable[[Cursor | None], Page[Any]]) -> list[Any]:
    found: list[Any] = []
    cursor = None
    while True:
        page = fetch(cursor)
        found.extend(page.items)
        cursor = page.next
        if cursor is None:
            return found


def _documents(storage: Storage, scope: Tree) -> list[tuple[str, str | None]]:
    rows = _all(
        lambda cursor: storage.scan_documents(
            DocumentQuery({"scope": scope, "at": "current"}), 128, cursor
        )
    )
    return [(row.to_tree()["kind"], row.to_tree().get("key")) for row in rows]


def check_exact_import(storage: Storage, lines: list[tuple[str, str]]) -> None:
    """Require the session documents to be the header and this import, exactly.

    The ordinary tool stops (DE44k) are part of a stage written since then,
    with a valid value; a stage written before has none.
    """
    from .tool_stops import TOOL_STOPS, stored

    expected: set[tuple[str, str | None]] = {(HEADER.kind, None), (IMPORT.kind, None)}
    expected |= {(ENTRY.kind, str(seq)) for seq in range(1, len(lines) + 1)}
    expected |= {(LEGACY_ID.kind, legacy_id) for legacy_id, _ in lines}
    found = _documents(storage, {"kind": "session"})
    if (TOOL_STOPS.kind, None) in found:
        try:
            stored(storage)
        except Exception as exc:  # noqa: BLE001 - an invalid value is damage
            raise LegacyImportError("staged history is damaged") from exc
        expected.add((TOOL_STOPS.kind, None))
    if len(found) != len(expected) or set(found) != expected:
        raise LegacyImportError("staged history is damaged")
    from .sqlite import SqliteStorage

    if type(storage) is not SqliteStorage:
        raise LegacyImportError("staged history needs a SQLite store")
    with storage._authority() as connection:
        # Retired rows count too: a stage never retires a document.
        (rows,) = connection.execute(
            "SELECT count(*) FROM documents WHERE scope_kind = 'session'"
        ).fetchone()
    if rows != len(expected):
        raise LegacyImportError("staged history is damaged")


def check_no_execution(storage: Storage, conversation_id: int) -> None:
    """Require a store without submissions, tasks, entries or run documents.

    The rows are counted in the store's own tables, so a row that names a
    missing conversation or task owner counts as well.
    """
    from .sqlite import SqliteStorage

    if type(storage) is not SqliteStorage:
        raise LegacyImportError("staged history needs a SQLite store")
    with storage._authority() as connection:
        busy = any(
            connection.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone()
            for table in ("entries", "tasks", "submissions", "submission_requests")
        )
        owned = connection.execute(
            "SELECT 1 FROM documents WHERE scope_kind != 'session' LIMIT 1"
        ).fetchone()
        found = [row[0] for row in connection.execute("SELECT id FROM conversations")]
    if busy or owned or found != [conversation_id]:
        raise LegacyImportError("staged store has execution state")


def store_seq(storage: Storage) -> int:
    """Return the store's next commit sequence; any later commit raises it."""
    from .sqlite import SqliteStorage

    if type(storage) is not SqliteStorage:
        raise LegacyImportError("staged history needs a SQLite store")
    with storage._authority() as connection:
        row = connection.execute("SELECT next_seq FROM durable_metadata").fetchone()
    if row is None or type(row[0]) is not int:
        raise LegacyImportError("staged store is damaged")
    return int(row[0])
