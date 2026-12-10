"""Test-only passive classification of a stored blocked call on both backends.

``classify_sqlite`` opens the actual store without migrating it and classifies
on the Session line. ``classify_memory`` copies its current records into a
fresh ``MemoryStorage`` first. Neither path writes to the original store.
"""

from pipy_harness.durable_product_api import (
    _paths,
    _tool_definition,
    _tool_tree,
)
from pipy_harness.native.durable.adjudication_policy import capture
from pipy_harness.native.durable.historical_evidence import classify
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.product_binding import header
from pipy_harness.native.durable.records import DocumentId
from pipy_harness.native.durable.recovery_catalog import RecoveryCatalog
from pipy_harness.native.durable.resolution_values import ResolutionError
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import StorageWrite, SubmissionQuery
from pipy_harness.native.durable.tool_execution import (
    _tool_definition as _captured_tool_definition,
)


def _classify_on(session, path, workspace, task_id, registry):
    path, workspace = _paths(path, workspace)
    # ``registry=None`` classifies under the header's own saved catalog.
    current = (
        None
        if registry is None
        else _tool_tree(
            _captured_tool_definition(_tool_definition(registry, workspace))
        )
    )

    def read():
        storage = session._owner.storage
        actual = header(storage, path, workspace)
        facts = capture(storage, task_id, actual)
        try:
            return classify(
                storage,
                facts,
                RecoveryCatalog.capture(
                    actual, actual["tools"] if current is None else current
                ),
            ).to_tree()
        except ResolutionError as error:
            return {"refused": error.code}

    return session.read_on_line(read)


def classify_sqlite(path, workspace, task_id, registry):
    session = Session(
        open_sqlite_storage(str(path), mode="open", schema_policy="validate_current")
    )
    try:
        return _classify_on(session, path, workspace, task_id, registry)
    finally:
        session.close()


def mirror(path, records):
    """A MemoryStorage holding the store's current records (no history)."""
    source = open_sqlite_storage(
        str(path), mode="open", schema_policy="validate_current"
    )
    try:
        writes = [
            {"type": table, "value": record}
            for table, name in (
                ("conversation", "conversations"),
                ("task", "tasks"),
                ("entry", "entries"),
            )
            for record in records[name]
        ]
        cursor = None
        while True:
            page = source.scan_submissions(SubmissionQuery({}), 128, cursor)
            writes += [{"type": "submission", "value": r.to_tree()} for r in page.items]
            cursor = page.next
            if cursor is None:
                break
        for record in records["documents"]:
            if record.get("retiredAt") is not None:
                continue
            found = source.document(DocumentId(record["id"])).to_tree()
            writes.append(
                {
                    "type": "document.create",
                    "record": {
                        k: v
                        for k, v in record.items()
                        if k not in ("createdAt", "retiredAt")
                    },
                    "content": {
                        "kind": "base",
                        "version": found["version"],
                        "value": found["value"],
                    },
                }
            )
    finally:
        source.close()
    memory = MemoryStorage()
    result = memory.commit((tuple(StorageWrite(w) for w in writes),), lambda *_: None)
    assert result.stored == 1 and result.refused is None, result.refused
    return memory


def classify_memory(path, workspace, task_id, registry, records):
    memory = mirror(path, records)
    session = Session(memory)
    try:
        # MemoryStorage changes its state in place (DE-memidx) and replaces it
        # on an ID mint, so an equal detached copy proves the classification
        # wrote and minted nothing.
        state = memory._state.detached()
        found = _classify_on(session, path, workspace, task_id, registry)
        assert memory._state == state
        return found
    finally:
        session.close()
