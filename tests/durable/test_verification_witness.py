"""Private DE13f readers. The source writes its record at the original call boundary."""

import asyncio
import json
import sqlite3
from contextlib import closing

import pytest
from test_product_session import profile, tools
from tool_support import CountedWire, InfrastructureFailureFirst, counts
from verify_blocked_support import frozen, install_backend

from pipy_harness.native.durable.adjudication import fingerprint
from pipy_harness.native.durable.adjudication_policy import capture
from pipy_harness.native.durable.inspection_read import entries, tasks
from pipy_harness.native.durable.product_binding import header
from pipy_harness.native.durable.recovery_catalog import RecoveryCatalog
from pipy_harness.native.durable.resolution_values import ResolutionError
from pipy_harness.native.durable.submissions import RUN
from pipy_harness.native.durable.tool_execution import PROGRESS_DOC, RECEIPT_DOC, _Tool
from pipy_harness.sdk import (
    create_durable_product_session,
    open_durable_product_session,
)


def export(path, record):
    path.write_text(
        json.dumps({"version": 1, "record": record, "digest": fingerprint(record)})
    )
    return path


def test_closed_source_formats(tmp_path):
    from pipy_harness.native.durable.verification_witness import read_witness

    attempt = {
        "store": "/example/db",
        "workspace": "/example",
        "root": 2,
        "initial_entry": 1,
        "initial_digest": "0" * 64,
        "request_id": None,
        "conversation": 1,
        "parent": 2,
        "task": 3,
        "assistant": 4,
        "call_id": "c",
        "tool": "write",
        "key": "k",
    }
    source = {
        "source": "effect",
        "id": "tx-99",
        "state": "closed_unapplied",
        "attempt": attempt,
        "all_effects": True,
        "writers_closed": True,
    }
    path = tmp_path / "export.json"
    assert read_witness(export(path, source)).decision == "not_applied"
    valid = path.read_bytes()
    path.write_bytes(valid.ljust(65536))
    assert read_witness(path).decision == "not_applied"
    for wrong in (
        {**source, "state": "reserved"},
        {**source, "all_effects": 1},
        {**source, "writers_closed": False},
        {**source, "attempt": {**attempt, "key": None}},
        {**source, "id": ""},
        {**source, "verdict": "applied"},
        {**source, "source": "unknown"},
        {**source, "attempt": {**attempt, "task": True}},
        {**source, "attempt": {"call_id": "c"}},
        {**source, "attempt": {**attempt, "extra": 0}},
    ):
        with pytest.raises(ResolutionError):
            read_witness(export(path, wrong))
    for raw in (
        b"[]",
        b"{}{}",
        b'{"version":1,"version":1}',
        b'{"x":{"a":1,"a":2}}',
        b'{"x":NaN}',
        valid.ljust(65537),
        valid.replace(
            b'"state": "closed_unapplied"',
            b'"state": "reserved", "state": "closed_unapplied"',
        ),
        valid.replace(b'"task": 3', b'"task": 123, "task": 3'),
        b"[" * 5000 + b"]" * 5000,
        b"\xff",
        json.dumps(
            {"version": True, "record": source, "digest": fingerprint(source)}
        ).encode(),
        json.dumps(
            {
                "version": 1,
                "record": {**source, "id": "tx-2"},
                "digest": fingerprint(source),
            }
        ).encode(),
    ):
        path.write_bytes(raw)
        with pytest.raises(ResolutionError):
            read_witness(path)
    with pytest.raises(ResolutionError):
        read_witness(tmp_path / "missing")


def instrument_sources(tmp_path, monkeypatch, source, attempt):
    original = _Tool._prepared

    class LedgerPort(InfrastructureFailureFirst):
        def invoke(self, request, context):
            # The independent ledger stores the join in the same commit as its effect.
            record = {
                "source": "effect",
                "id": "txn-17",
                "state": "committed",
                "attempt": {**attempt, "key": context.call_key},
            }
            with closing(sqlite3.connect(tmp_path / "effects.sqlite")) as db, db:
                db.execute("CREATE TABLE source_row (record TEXT)")
                db.execute(
                    "CREATE TRIGGER record_commit AFTER INSERT ON applications BEGIN "
                    "INSERT INTO source_row SELECT record FROM pending_record; END"
                )
                db.execute("CREATE TABLE pending_record (record TEXT)")
                db.execute(
                    "INSERT INTO pending_record VALUES (?)", (json.dumps(record),)
                )
            return super().invoke(request, context)

    async def boundary(
        self, record, runtime, context, previous, model, registration, hooks
    ):
        if model.call.tool_name != "keyed":
            # A sibling of the round runs beside the held call (DE25e).
            return await original(
                self, record, runtime, context, previous, model, registration, hooks
            )
        attempt.update(
            parent=record["owner"],
            task=record["id"],
            assistant=record["input"]["assistant"],
            call_id=model.call.provider_correlation_id,
            tool=model.call.tool_name,
            key=None,
        )
        if source == "journal":
            # The admission authority records and enforces a final pre-dispatch rejection.
            with (tmp_path / "journal.json").open("x") as journal:
                json.dump(
                    {
                        "source": source,
                        "id": "reject-4",
                        "state": "rejected_before_dispatch",
                        "attempt": attempt,
                    },
                    journal,
                )
            await self.block(runtime, previous, None, "incompatible", record["input"])
        else:
            await original(
                self, record, runtime, context, previous, model, registration, hooks
            )

    monkeypatch.setattr(_Tool, "_prepared", boundary)
    return tools(tmp_path, port_type=LedgerPort)


async def original_call(tmp_path, path, source, attempt, registry, *, names=("keyed",)):
    options = dict(
        workspace=tmp_path,
        profile=profile(tmp_path, CountedWire(tmp_path, names)),
        tools=registry,
    )

    async with await create_durable_product_session(path, **options) as product:
        admission = await product.submit("original", request_id="original-request")
        session = product._session
        entry = await session.aread_on_line(
            lambda: entries(session._owner.storage, admission.conversation_id)[
                admission.entry_id
            ].to_tree()
        )
        attempt.update(
            store=str(path),
            workspace=str(tmp_path),
            root=admission.generation_task_id,
            initial_entry=admission.entry_id,
            initial_digest=fingerprint(entry),
            request_id="original-request",
            conversation=admission.conversation_id,
        )
        assert (await product.resume()).status == "held"
        if source == "effect":
            # Typed lost-intent control over an actual committed append with lost reporting.
            child = await session.aread_on_line(
                lambda: next(
                    t
                    for t in tasks(session._owner.storage)
                    if t["id"] == attempt["task"]
                )
            )
            frame = {
                "version": 1,
                "phase": "blocked",
                "intent": None,
                "reason": "incompatible",
                "call": child["input"],
            }
            await asyncio.to_thread(
                session.commit,
                lambda tx: tx.set_task(
                    {**child, "state": {"status": "pending", "checkpoint": frame}}
                ),
            )
    if source == "journal":
        record = json.loads((tmp_path / "journal.json").read_text())
    else:
        with closing(
            sqlite3.connect(
                (tmp_path / "effects.sqlite").as_uri() + "?mode=ro", uri=True
            )
        ) as db:
            ((raw,),) = db.execute("SELECT record FROM source_row")
            record = json.loads(raw)
    return record, options


async def reject_mismatches(check, record):
    for key, value in record["attempt"].items():
        wrong = value + 1 if type(value) is int else "wrong"
        if key == "initial_digest":
            wrong = "1" * 64
        with pytest.raises(ResolutionError):
            await check({**record, "attempt": {**record["attempt"], key: wrong}})


@pytest.mark.parametrize("backend", ["memory", "sqlite"])
@pytest.mark.parametrize("source", ["journal", "effect"])
def test_original_source_binds_only_its_attempt_after_reopen(
    tmp_path, monkeypatch, backend, source
):
    from pipy_harness.native.durable.verification_witness import (
        bind_witness,
        read_witness,
    )

    handles = install_backend(monkeypatch, backend)
    path, evidence = tmp_path / "product.sqlite", tmp_path / "export.json"
    attempt = {}
    registry = instrument_sources(tmp_path, monkeypatch, source, attempt)

    async def scenario():
        record, options = await original_call(tmp_path, path, source, attempt, registry)
        before = counts(tmp_path)
        assert before["calls"] == before["applications"] == int(source == "effect")
        async with await open_durable_product_session(path, **options) as product:
            session = product._session

            async def check(original_record):
                witness = read_witness(export(evidence, original_record))

                def read():
                    storage = session._owner.storage
                    actual = header(storage, path, tmp_path)
                    return bind_witness(
                        storage,
                        capture(storage, attempt["task"], actual),
                        RecoveryCatalog.capture(actual, actual["tools"]),
                        witness,
                    )

                return await session.aread_on_line(read)

            unchanged = frozen(handles, tmp_path)
            assert await check(record) == (
                "applied" if source == "effect" else "not_applied"
            )
            await reject_mismatches(check, record)
            with pytest.raises(ResolutionError):
                await check({**record, "state": "reserved"})
            assert frozen(handles, tmp_path) == unchanged

            def change_input(tx, transform):
                child = tx.task(attempt["task"]).to_tree()
                child["input"]["assistant"] = transform(attempt["assistant"])
                tx.set_task(child)

            await asyncio.to_thread(session.commit, lambda tx: change_input(tx, float))
            with pytest.raises(ResolutionError):
                await check(record)
            await asyncio.to_thread(session.commit, lambda tx: change_input(tx, int))

            def set_active(tx, active):
                run = tx.doc(
                    RUN,
                    conversation_id=attempt["conversation"],
                    key=str(attempt["root"]),
                    seed=None,
                )
                run["active"] = active

            await asyncio.to_thread(session.commit, lambda tx: set_active(tx, False))
            with pytest.raises(ResolutionError):
                await check(record)
            await asyncio.to_thread(session.commit, lambda tx: set_active(tx, True))

            if source == "effect":
                with pytest.raises(ResolutionError):
                    await check(
                        {
                            **record,
                            "source": "journal",
                            "state": "rejected_before_dispatch",
                        }
                    )
                await asyncio.to_thread(
                    session.commit,
                    lambda tx: tx.doc(
                        PROGRESS_DOC, task_id=attempt["task"]
                    ).__setitem__("key", "alien"),
                )
                with pytest.raises(ResolutionError):
                    await check(record)
            await asyncio.to_thread(
                session.commit,
                lambda tx: tx.doc(RECEIPT_DOC, task_id=attempt["task"]).update(
                    {"opaque": True}
                ),
            )
            with pytest.raises(ResolutionError, match="receipt_held_needs_repair"):
                await check(record)
        assert counts(tmp_path) == before

    asyncio.run(asyncio.wait_for(scenario(), 30))
