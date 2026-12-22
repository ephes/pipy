"""DE13e test support: held products with stored receipt controls, on both stores.

``backends`` replaces only storage creation, like the DE18a rig: each reopen
gets a fresh Session and owner over the retained Memory state, or the actual
SQLite file. The receipt controls rewrite one field of a current hold and are
typed controls, never historical evidence.
"""

import asyncio
import json
import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timezone

from task_migration_support import ObservedStorage
from test_historical_evidence_matrix import install_control
from test_product_session import profile, tools
from tool_support import CountedWire, Keyed, reporting_infrastructure_failure

from pipy_harness import durable_product_store
from pipy_harness.native.agent.tools import ToolExecutionOutcome, ToolExecutor
from pipy_harness.native.durable.documents import resolve
from pipy_harness.native.durable.historical_evidence import VERIFICATION
from pipy_harness.native.durable.inspection_read import (
    entries,
    peek_document,
    round_facts,
    tasks,
)
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.records import DocumentId
from pipy_harness.native.durable.recovery_catalog import HEADER
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.tool_execution import PROGRESS_DOC, RECEIPT_DOC
from pipy_harness.native.durable.tool_values import native_tool_output, receipt
from pipy_harness.sdk import create_durable_product_session

NONCE = "e" * 32


def install_backend(monkeypatch, backend):
    handles = {}
    open_sqlite = durable_product_store.open_sqlite_storage

    def open_store(path, *, mode, **kwargs):
        if backend == "sqlite":
            inner = open_sqlite(path, mode=mode, **kwargs)
        else:
            inner = MemoryStorage()
            if mode == "open":
                previous = handles[path].inner
                with previous._lock:
                    inner._state = previous._state
        handles[path] = ObservedStorage(inner)
        return handles[path]

    monkeypatch.setattr(durable_product_store, "open_sqlite_storage", open_store)
    handles["backend"] = backend
    return handles


def frozen(handles, root):
    """Every record and revision (SQLite), or a detached copy of Memory's state.

    Memory applies a batch to its state in place (DE-memidx), so only a copy,
    not the state object, shows that nothing was written.
    """
    path = str(root / "product.sqlite")
    if handles["backend"] == "memory":
        return ("memory", handles[path].inner._state.detached())
    with closing(
        sqlite3.connect(
            (root / "product.sqlite").resolve().as_uri() + "?mode=ro", uri=True
        )
    ) as db:
        db.execute("BEGIN")
        return {
            table: list(db.execute("SELECT * FROM " + table + " ORDER BY rowid"))
            for table in (
                "conversations",
                "tasks",
                "entries",
                "documents",
                "document_revisions",
                "record_ids",
                "submissions",
            )
        }


def revisions(handles, root, document_id):
    if handles["backend"] == "memory":
        return None
    with closing(sqlite3.connect(root / "product.sqlite")) as db:
        return list(
            db.execute(
                "SELECT * FROM document_revisions WHERE document_id=? ORDER BY seq",
                (document_id,),
            )
        )


def terminating_receipt(original, call, *, intent=True):
    result = replace(ToolExecutor({}).error_result(call, "CONTROL"), terminate=True)
    saved = {
        "version": 1,
        "call": original["call"],
        "key": original["key"],
        "intent": original if intent else None,
        "nativeToolOutput": native_tool_output(
            ToolExecutionOutcome(result), datetime(2026, 12, 9, tzinfo=timezone.utc)
        ),
    }
    _, outcome = receipt(saved)
    assert outcome.result.terminate
    return saved


def _child(product):
    def read():
        storage = product._session._owner.storage
        rows = tasks(storage)
        child = next(
            r
            for r in rows
            if r["kind"] == "pi.tool"
            and r["state"]["status"] == "pending"
            and r["state"]["checkpoint"].get("phase") == "blocked"
        )
        parent = next(r for r in rows if r["id"] == child["owner"])
        _, assistant, _, _ = round_facts(storage, parent, rows)
        call = next(
            c
            for c in assistant.tool_calls
            if c.provider_correlation_id == child["input"]["callId"]
        )
        return child, call

    return product._session.read_on_line(read)


OWN = (
    "corrupt-progress",
    "differing-frame-intent",
    "terminate",
    "plain",
    "terminate-null-prepared",
    "output-list",
)


def install(product, name):
    """A matrix control, or one of DE13e's own over the same hold."""
    if name in OWN:
        child, call = _child(product)
        original = child["state"]["checkpoint"]["intent"]
        if name == "terminate":
            value = terminating_receipt(original, call)
        elif name == "terminate-null-prepared":
            value = terminating_receipt(original, call, intent=False)
        elif name == "output-list":
            from test_historical_evidence_matrix import _receipt

            value = {**_receipt(original, call), "nativeToolOutput": []}
        else:
            from test_historical_evidence_matrix import _receipt

            changed = {**original, "arguments": {"x": 99}}
            value = _receipt(
                changed if name == "differing-frame-intent" else original, call
            )

        def change(tx):
            tx.doc(RECEIPT_DOC, task_id=child["id"]).update(value)
            if name == "corrupt-progress":
                doc = tx.doc(PROGRESS_DOC, task_id=child["id"])
                doc.clear()
                doc.update({"opaque": "irrelevant corrupt progress"})
            tx.set_task(
                {
                    **child,
                    "state": {
                        "status": "pending",
                        "checkpoint": {
                            **child["state"]["checkpoint"],
                            "reason": "invalid_result",
                        },
                    },
                }
            )

        product._session.commit(change)
        return child["id"]
    return install_control(product, name)


class KeyedReportingLoss(Keyed):
    """Lose reporting after the first ``keyed`` effect, whatever ran before."""

    def invoke(self, request, context):
        result = super().invoke(request, context)
        if self.definition.name == "keyed" and keyed_calls(self.root) == 1:
            return reporting_infrastructure_failure(self.root, request, context, result)
        return result


async def held(root, name, *, names=("keyed", "later")):
    """A real reporting-loss hold, then one stored-receipt control."""
    registry = tools(root, port_type=KeyedReportingLoss)
    async with await create_durable_product_session(
        root / "product.sqlite",
        workspace=root,
        profile=profile(root, CountedWire(root, names)),
        tools=registry,
    ) as product:
        admission = await product.submit("input")
        assert (await product.resume()).status == "held"
        task_id = await asyncio.to_thread(install, product, name)
        return admission.conversation_id, task_id


def keyed_calls(root):
    with closing(sqlite3.connect(root / "effects.sqlite")) as db:
        return db.execute("SELECT count(*) FROM calls WHERE name='keyed'").fetchone()[0]


def receipt_material(product, cid, task_id):
    def read():
        storage = product._session._owner.storage
        found = peek_document(storage, RECEIPT_DOC, cid, task_id, opaque=True)
        record = storage.find_document(resolve(RECEIPT_DOC, task_id=task_id)[1])
        return found, None if record is None else record.to_tree()

    return product._session.read_on_line(read)


def state(product, cid, task_id):
    def read():
        storage = product._session._owner.storage
        record = storage.find_document(resolve(HEADER)[1])
        header = document(storage, record.id)["value"]
        return {
            "task": storage.task(task_id).to_tree(),
            "audit": peek_document(storage, VERIFICATION, cid, key=NONCE),
            "header": header,
            "results": [
                r.to_tree()
                for r in entries(storage, cid).values()
                if r.to_tree()["kind"] == "pi.tool-result"
            ],
        }

    return product._session.read_on_line(read)


def tool_messages(root):
    """Every provider request's messages, in order."""
    with closing(sqlite3.connect(root / "effects.sqlite")) as db:
        bodies = [json.loads(b) for (b,) in db.execute("SELECT body FROM providers")]
    return [body["messages"] for body in bodies]


def stored_marker(path):
    """The header's verification marker, read cold from a SQLite file."""
    session = Session(
        durable_product_store.open_sqlite_storage(
            str(path), mode="open", schema_policy="validate_current"
        )
    )
    try:

        def read():
            storage = session._owner.storage
            record = storage.find_document(resolve(HEADER)[1])
            return document(storage, record.id)["value"].get("verification")

        return session.read_on_line(read)
    finally:
        session.close()


def document(storage, record_id):
    return storage.document(DocumentId(record_id)).to_tree()
