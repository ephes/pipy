"""Private witness settlement through an ordinary scheduler and a cold reader."""

import asyncio
import json

import pytest
from test_verification_witness import export, instrument_sources, original_call
from tool_support import InfrastructureFailureFirst, counts
from verify_blocked_support import NONCE, install_backend, state, tool_messages

from pipy_harness.native.agent.messages import AgentToolResultMessage
from pipy_harness.native.durable.adjudication_policy import capture
from pipy_harness.native.durable.product_binding import header
from pipy_harness.native.durable.recovery_catalog import RecoveryCatalog
from pipy_harness.native.durable.verification_witness import read_witness
from pipy_harness.sdk import DurableProductError, open_durable_product_session


async def decide(product, path, record):
    from pipy_harness.native.durable.verified_settlement import stage_witness

    task_id = record["attempt"]["task"]
    witness = read_witness(export(path.parent / "export.json", record))
    session = product._session

    def change(tx):
        storage = session._owner.storage
        actual = header(storage, path, path.parent)
        facts = capture(storage, task_id, actual)
        stage_witness(
            tx,
            storage,
            facts,
            RecoveryCatalog.capture(actual, actual["tools"]),
            witness,
            NONCE,
        )

    await asyncio.to_thread(session.commit, change)


@pytest.mark.parametrize("backend", ["memory", "sqlite"])
@pytest.mark.parametrize("source", ["journal", "effect"])
def test_witness_settles_original_child_and_projects_once(
    tmp_path, monkeypatch, backend, source
):
    install_backend(monkeypatch, backend)
    path, attempt = tmp_path / "product.sqlite", {}
    original_invoke = InfrastructureFailureFirst.invoke

    def reported(port, request, context):
        context.output_sink("original progress")
        context.report_diagnostic(severity="warning", message="original diagnostic")
        context.report_details({"observed": True})
        return original_invoke(port, request, context)

    monkeypatch.setattr(InfrastructureFailureFirst, "invoke", reported)
    registry = instrument_sources(tmp_path, monkeypatch, source, attempt)
    error = (
        "The operation was not applied."
        if source == "journal"
        else "An effect was recorded. The original tool result is unavailable."
    )

    async def scenario():
        record, options = await original_call(tmp_path, path, source, attempt, registry)
        task_id, cid = attempt["task"], attempt["conversation"]
        original = counts(tmp_path)
        async with await open_durable_product_session(path, **options) as product:
            with pytest.raises(DurableProductError, match="not_supported"):
                await product.verify_blocked(task_id, nonce=NONCE, witness=record)
            await decide(product, path, record)
            if source == "effect":
                # Once decided, the original private progress document stops
                # determining what the model sees.
                from pipy_harness.native.durable.tool_execution import PROGRESS_DOC

                await asyncio.to_thread(
                    product._session.commit,
                    lambda tx: tx.doc(PROGRESS_DOC, task_id=task_id).__setitem__(
                        "output", "changed later"
                    ),
                )
        async with await open_durable_product_session(
            path, **{**options, "tools": {}}
        ) as product:
            assert (await product.inspect(task_id)).phase == "settle"
            assert (await product.resume()).inspection.outcome == "completed"
            saved = await asyncio.to_thread(state, product, cid, task_id)
            (entry,) = saved["results"]
            assert set(entry["data"]) == {"nativeVerifiedFailure"}
            from pipy_harness.native.legacy_export import _message

            assert _message(entry).is_error
            assert entry["byTaskId"] == task_id
            assert saved["task"]["state"]["outcome"] == {
                "status": "failed",
                "error": {
                    "message": error,
                    "detail": {
                        "reason": "verified",
                        "decision": "applied" if source == "effect" else "not_applied",
                    },
                },
                "result": {"kind": "model", "entryId": entry["id"]},
            }
            assert saved["header"]["verification"] == 1
        if backend == "sqlite":
            from cli_process_support import run_cli

            result = await asyncio.to_thread(
                run_cli,
                tmp_path,
                "verified",
                [
                    "resume",
                    "--store",
                    str(path),
                    "--workspace",
                    str(tmp_path),
                    "--format",
                    "json",
                ],
            )
            assert result.returncode == 0, result.stderr
            out = result.stdout.decode()
            assert error in out and record["id"] not in out and NONCE not in out
            if record["attempt"]["key"] is not None:
                assert record["attempt"]["key"] not in out
        async with await open_durable_product_session(path, **options) as product:
            assert (await product.inspect(task_id)).outcome == "failed"
            assert (await product.resume()).inspection.outcome == "completed"
            for fork in (False, True):
                if fork:
                    await product.fork(entry["id"])
                watch = await product.observe_completed()
                (message,) = [
                    m.decode()
                    for m in watch.snapshot.messages
                    if isinstance(m.decode(), AgentToolResultMessage)
                ]
                assert message.provider_correlation_id == attempt["call_id"]
                assert message.is_error and error in message.content.value
                if source == "effect":
                    assert message.details == {"observed": True}
                    assert "changed later" not in message.content.value
                    assert "original progress" in message.content.value
                    assert "original diagnostic" in message.content.value
                watch.stop()
        after = counts(tmp_path)
        assert after == {**original, "providers": original["providers"] + 1}
        (reply,) = [m for m in tool_messages(tmp_path)[-1] if m["role"] == "tool"]
        assert error in json.dumps(reply)
        assert record["id"] not in json.dumps(reply)
        assert NONCE not in json.dumps(reply)

    asyncio.run(asyncio.wait_for(scenario(), 30))


def damage_record(handles, path, kind, value):
    """Replace one persisted record body between owners, keeping its identity."""
    import sqlite3
    from contextlib import closing
    from dataclasses import replace

    from pipy_harness.native.durable.records import RECORD_TYPES
    from pipy_harness.native.durable.sqlite import _encode

    if handles["backend"] == "sqlite":
        with closing(sqlite3.connect(path)) as db, db:
            table = {"entry": "entries", "task": "tasks"}[kind]
            db.execute(
                f"UPDATE {table} SET record=? WHERE id=?", (_encode(value), value["id"])
            )
    else:
        inner = handles[str(path)].inner
        state = inner._state
        table = {**state.tables[kind], value["id"]: RECORD_TYPES[kind](value)}
        inner._state = replace(state, tables={**state.tables, kind: table})


@pytest.mark.parametrize("backend", ["memory", "sqlite"])
@pytest.mark.parametrize("wrong", ["checkpoint", "entry", "terminal_link"])
def test_damage_refuses_cold_readers(tmp_path, monkeypatch, backend, wrong, capfd):
    from pipy_harness.durable_cli import durable_main
    from pipy_harness.native.durable.completed_projection import ProjectionClosed

    handles = install_backend(monkeypatch, backend)
    path, attempt = tmp_path / "product.sqlite", {}
    registry = instrument_sources(tmp_path, monkeypatch, "journal", attempt)

    async def scenario():
        record, options = await original_call(
            tmp_path, path, "journal", attempt, registry
        )
        task_id, cid = attempt["task"], attempt["conversation"]
        async with await open_durable_product_session(path, **options) as product:
            await decide(product, path, record)
            if wrong != "checkpoint":
                assert (await product.resume()).inspection.outcome == "completed"
            saved = await asyncio.to_thread(state, product, cid, task_id)
            task = saved["task"]
            if wrong == "checkpoint":
                task["state"]["checkpoint"] = {"phase": "call"}
            elif wrong == "terminal_link":
                task["state"]["outcome"]["result"]["entryId"] = attempt["assistant"]

        if wrong == "entry":
            (entry,) = saved["results"]
            # The model text agrees with both, so only a closed reader catches this.
            entry["data"]["nativeVerifiedFailure"]["retained"]["unrecognized"] = True
            damage_record(handles, path, "entry", entry)
        else:
            damage_record(handles, path, "task", task)
        before = counts(tmp_path)
        async with await open_durable_product_session(path, **options) as product:
            with pytest.raises(DurableProductError, match="incompatible"):
                await product.verify_blocked(
                    task_id, nonce=NONCE, witness=path.parent / "export.json"
                )
            assert (await product.inspect(task_id)).compatibility == "unsupported"
            with pytest.raises(ProjectionClosed, match="capture_error"):
                await product.observe_completed()
            with pytest.raises(DurableProductError, match="unavailable"):
                await product.resume()
            if wrong != "checkpoint":
                with pytest.raises(DurableProductError, match="incompatible"):
                    await product.clone()
        assert counts(tmp_path) == before

    asyncio.run(asyncio.wait_for(scenario(), 30))
    if backend == "sqlite":
        assert (
            durable_main(
                ["inspect", "--store", str(path), "--task", str(attempt["task"])]
            )
            == 0
        )
        out, err = capfd.readouterr()
        (row,) = json.loads(out)["tasks"]
        assert row["compatibility"] == "unsupported" and row["reason"] == "incompatible"
        assert not err and NONCE not in out


@pytest.mark.parametrize("backend", ["memory", "sqlite"])
@pytest.mark.parametrize("source", ["journal", "effect"])
def test_parent_abort_preserves_verified_failure(
    tmp_path, monkeypatch, backend, source
):
    from pipy_harness.native.durable.generation import _close_aborted_round
    from pipy_harness.native.durable.ordinary_abort import _mark_row
    from pipy_harness.native.durable.scheduler import TaskTx, _state
    from pipy_harness.native.durable.tool_execution import settle_aborted_tool

    install_backend(monkeypatch, backend)
    path, attempt = tmp_path / "product.sqlite", {}
    registry = instrument_sources(tmp_path, monkeypatch, source, attempt)

    async def scenario():
        record, options = await original_call(tmp_path, path, source, attempt, registry)
        task_id, parent, cid = (
            attempt["task"],
            attempt["parent"],
            attempt["conversation"],
        )
        original = counts(tmp_path)

        # A waiting product generation has no public abort. Drive its actual
        # cleanup transactions on the persisted round, as in test_tool_rounds.
        async def mark(tx):
            rows = [(await tx.task(task)).to_tree() for task in (parent, task_id)]
            for row in rows:
                _mark_row(tx, row)

        async def abort_child(tx):
            child = (await tx.task(task_id)).to_tree()
            ending = await settle_aborted_tool(TaskTx(tx, cid, task_id), child)
            tx.set_task(_state(child, ending))

        async def close_parent(tx):
            row = (await tx.task(parent)).to_tree()
            await _close_aborted_round(TaskTx(tx, cid, parent), row)
            tx.set_task(
                _state(row, {"status": "terminal", "outcome": {"status": "aborted"}})
            )

        async with await open_durable_product_session(path, **options) as product:
            witness = export(tmp_path / "abort-witness.json", record)
            ack = await product.verify_blocked(task_id, nonce=NONCE, witness=witness)
            await product._session.acommit(mark)
            await product._session._acommit(
                abort_child, conversation_id=cid, task_id=task_id
            )
            await product._session._acommit(
                close_parent, conversation_id=cid, task_id=parent
            )
        async with await open_durable_product_session(path, **options) as product:
            saved = await asyncio.to_thread(state, product, cid, task_id)
            (entry,) = saved["results"]
            decision = "applied" if source == "effect" else "not_applied"
            assert entry["data"]["nativeVerifiedFailure"]["decision"] == decision
            assert (
                await product.verify_blocked(task_id, nonce=NONCE, witness=witness)
                == ack
            )
            outcome = saved["task"]["state"]["outcome"]
            assert outcome["status"] == "failed"
            assert outcome["result"] == {"kind": "model", "entryId": entry["id"]}
            assert (await product.inspect(task_id)).outcome == "failed"
            watch = await product.observe_completed()
            (result,) = [
                m.decode()
                for m in watch.snapshot.messages
                if isinstance(m.decode(), AgentToolResultMessage)
            ]
            assert result.provider_correlation_id == attempt["call_id"]
            assert (
                result.is_error and outcome["error"]["message"] in result.content.value
            )
            watch.stop()
        assert counts(tmp_path) == original

    asyncio.run(asyncio.wait_for(scenario(), 30))
