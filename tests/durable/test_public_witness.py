"""Public verification on the original journal/ledger attempts and retained stores."""

import asyncio
import json
import threading
from dataclasses import replace

import pytest
from adjudication_sdk_support import cli, disk_logical
from test_verification_witness import export, instrument_sources, original_call
from tool_support import counts
from verify_blocked_support import NONCE, install_backend, state

from pipy_harness.native.durable import adjudication, verified_settlement
from pipy_harness.native.durable.resolution_values import ResolutionError
from pipy_harness.native.durable.tool_execution import RECEIPT_DOC
from pipy_harness.sdk import DurableProductError, open_durable_product_session


@pytest.fixture(params=["memory", "sqlite"])
def stores(monkeypatch, request):
    return install_backend(monkeypatch, request.param)


def frozen(stores, root):
    """Include allocation and submission counters in each no-write comparison."""
    path = root / "product.sqlite"
    if stores["backend"] == "memory":
        return stores[str(path)].inner._state
    return disk_logical(path)


async def original(root, monkeypatch, source="journal", *, sequential=False):
    path = root / "product.sqlite"
    attempt = {}
    registry = instrument_sources(root, monkeypatch, source, attempt)
    names = ("keyed", "later") if sequential else ("keyed",)
    if sequential:
        port = registry["keyed"].port
        port.definition = replace(port.definition, execution_mode="sequential")
    record, options = await original_call(
        root, path, source, attempt, registry, names=names
    )
    return path, options, record, export(root / "witness.json", record)


@pytest.mark.parametrize("source", ["journal", "effect"])
def test_witness_races_replay_and_cold_settlement(
    tmp_path, stores, monkeypatch, source
):
    async def scenario():
        path, options, record, witness = await original(tmp_path, monkeypatch, source)
        cid, task = (record["attempt"][key] for key in ("conversation", "task"))
        before = counts(tmp_path)
        decision = "applied" if source == "effect" else "not_applied"
        other = export(tmp_path / "other.json", {**record, "id": "different-record"})
        async with await open_durable_product_session(path, **options) as product:
            # Race on a live owner paused at the hold.
            assert (await product.resume()).status == "held"
            ack, equal, conflict, second, c2, retry, resumed = await asyncio.gather(
                product.verify_blocked(task, nonce=NONCE, witness=witness),
                product.verify_blocked(task, nonce=NONCE, witness=witness),
                product.verify_blocked(task, nonce=NONCE, witness=other),
                product.verify_blocked(task, nonce="f" * 32, witness=witness),
                product.adjudicate_interrupted(task, nonce=NONCE),
                product.authorize_retry(task, nonce=NONCE),
                product.resume(),
                return_exceptions=True,
            )
            assert ack.to_tree() == {"task_id": task, "decision": decision}
            assert equal == ack and conflict.code == "conflict"
            assert second.code == c2.code == retry.code == "not_supported"
            assert resumed.inspection.outcome == "completed"
            saved = await asyncio.to_thread(state, product, cid, task)
            (entry,) = saved["results"]
            assert entry["data"]["nativeVerifiedFailure"]["decision"] == decision
            assert saved["task"]["state"]["outcome"]["result"]["entryId"] == entry["id"]
        async with await open_durable_product_session(
            path, workspace=tmp_path
        ) as product:
            unchanged = frozen(stores, tmp_path)
            assert (
                await product.verify_blocked(task, nonce=NONCE, witness=witness) == ack
            )
            for target, evidence in ((task, None), (task, other), (task + 1, witness)):
                with pytest.raises(DurableProductError, match="conflict"):
                    await product.verify_blocked(target, nonce=NONCE, witness=evidence)
            assert frozen(stores, tmp_path) == unchanged
        assert counts(tmp_path) == {**before, "providers": before["providers"] + 1}

    asyncio.run(asyncio.wait_for(scenario(), 30))


def test_cli_accepts_export_and_requires_same_proposal_on_replay(tmp_path, monkeypatch):
    _, _, record, witness = asyncio.run(original(tmp_path, monkeypatch))
    task = record["attempt"]["task"]
    for label, kind, extra, expected in (
        ("fresh", "same", ("--witness", str(witness)), 0),
        ("cold", "none", ("--witness", str(witness)), 0),
        ("omitted", "none", (), 1),
        ("profile", "wrong", ("--witness", str(witness)), 1),
        ("syntax", "none", ("--witness",), 2),
    ):
        code, out, err, _ = cli(
            tmp_path,
            label,
            task,
            NONCE,
            kind=kind,
            action="verify-blocked",
            extra=extra,
        )
        assert code == expected, (out, err)
        if code == 0:
            assert json.loads(out) == dict(
                format="pipy-durable-output",
                version=1,
                operation="verify-blocked",
                task_id=task,
                decision="not_applied",
            )
        else:
            assert not out and str(witness) not in err and record["id"] not in err


def intervene(session, cut, record):
    task = record["attempt"]["task"]
    if cut == "abort":
        session.commit(
            lambda tx: tx.set_task({**tx.task(task).to_tree(), "abortRequested": True})
        )
    elif cut == "submission":
        from pipy_harness.native.durable.submissions import RUN

        attempt = record["attempt"]
        session.commit(
            lambda tx: tx.doc(
                RUN,
                conversation_id=attempt["conversation"],
                key=str(attempt["root"]),
                seed=None,
            ).__setitem__("active", False)
        )
    elif cut == "late_receipt":
        session.commit(lambda tx: tx.doc(RECEIPT_DOC, task_id=task).update({"late": 1}))


@pytest.mark.parametrize("cut", ["abort", "late_receipt", "submission"])
def test_witness_revalidates_on_the_committing_line(tmp_path, stores, monkeypatch, cut):
    async def scenario():
        path, options, record, witness = await original(tmp_path, monkeypatch)
        task = record["attempt"]["task"]
        before = counts(tmp_path)
        reached = []
        commit = adjudication.commit

        def inject(session, *args):
            intervene(session, cut, record)
            reached.append(frozen(stores, tmp_path))
            return commit(session, *args)

        async with await open_durable_product_session(path, **options) as product:
            with monkeypatch.context() as patch:
                patch.setattr(adjudication, "commit", inject)
                with pytest.raises(DurableProductError, match="stale"):
                    await product.verify_blocked(task, nonce=NONCE, witness=witness)
            assert reached == [frozen(stores, tmp_path)]
            if cut == "late_receipt":
                with pytest.raises(
                    DurableProductError, match="receipt_held_needs_repair"
                ):
                    await product.verify_blocked(task, nonce=NONCE, witness=witness)
        assert counts(tmp_path) == before

    asyncio.run(asyncio.wait_for(scenario(), 30))


@pytest.mark.parametrize("cut", ["rollback", "ack_loss"])
def test_failed_decision_call_recovers_actual_commit(
    tmp_path, stores, monkeypatch, cut
):
    async def scenario():
        path, options, record, witness = await original(tmp_path, monkeypatch)
        task = record["attempt"]["task"]
        before = counts(tmp_path)
        async with await open_durable_product_session(path, **options) as product:
            unchanged = frozen(stores, tmp_path)
            commit = adjudication.commit
            stage = verified_settlement.stage_witness

            def lose_ack(*args):
                commit(*args)
                raise RuntimeError("lost reply")

            def roll_back(*args):
                stage(*args)
                raise ResolutionError("unavailable")

            with monkeypatch.context() as patch:
                if cut == "ack_loss":
                    patch.setattr(adjudication, "commit", lose_ack)
                else:
                    patch.setattr(verified_settlement, "stage_witness", roll_back)
                with pytest.raises(DurableProductError, match="unavailable"):
                    await product.verify_blocked(task, nonce=NONCE, witness=witness)
            if cut == "rollback":
                if stores["backend"] == "memory":
                    # Memory reserves one unused document ID outside the aborted batch.
                    unchanged = replace(unchanged, next_id=unchanged.next_id + 1)
                assert frozen(stores, tmp_path) == unchanged
        async with await open_durable_product_session(path, **options) as product:
            assert (
                await product.verify_blocked(task, nonce=NONCE, witness=witness)
            ).decision == "not_applied"
        assert counts(tmp_path) == before

    asyncio.run(asyncio.wait_for(scenario(), 30))


def test_cancelled_verification_keeps_lease_until_commit(tmp_path, stores, monkeypatch):
    async def scenario():
        path, options, record, witness = await original(tmp_path, monkeypatch)
        task = record["attempt"]["task"]
        stage = verified_settlement.stage_witness
        entered, release = threading.Event(), threading.Event()

        def held(*args):
            stage(*args)
            entered.set()
            assert release.wait(10)

        async with await open_durable_product_session(path, **options) as product:
            with monkeypatch.context() as patch:
                patch.setattr(verified_settlement, "stage_witness", held)
                deciding = asyncio.create_task(
                    product.verify_blocked(task, nonce=NONCE, witness=witness)
                )
                try:
                    assert await asyncio.to_thread(entered.wait, 5)
                    deciding.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await deciding
                    closing = asyncio.create_task(product.close())
                    await asyncio.sleep(0)
                    assert not closing.done()
                finally:
                    release.set()
                await closing
        async with await open_durable_product_session(
            path, workspace=tmp_path
        ) as product:
            assert (
                await product.verify_blocked(task, nonce=NONCE, witness=witness)
            ).decision == "not_applied"

    asyncio.run(asyncio.wait_for(scenario(), 30))


def test_changed_catalog_holds_unstarted_sequential_slot(tmp_path, stores, monkeypatch):
    async def scenario():
        path, options, record, witness = await original(
            tmp_path, monkeypatch, sequential=True
        )
        changed = {**options, "tools": {}}
        task = record["attempt"]["task"]
        before = counts(tmp_path)
        async with await open_durable_product_session(path, **changed) as product:
            unchanged = frozen(stores, tmp_path)
            with pytest.raises(DurableProductError, match="incompatible"):
                await product.verify_blocked(task, nonce=NONCE, witness=witness)
            assert frozen(stores, tmp_path) == unchanged
        async with await open_durable_product_session(path, **options) as product:
            assert (
                await product.verify_blocked(task, nonce=NONCE, witness=witness)
            ).decision == "not_applied"
        async with await open_durable_product_session(path, **changed) as product:
            unchanged = frozen(stores, tmp_path)
            with pytest.raises(DurableProductError, match="incompatible"):
                await product.resume()
            assert frozen(stores, tmp_path) == unchanged
        assert counts(tmp_path) == before

    asyncio.run(asyncio.wait_for(scenario(), 30))


def stopped_observer(task, reached):
    def observed(publication):
        for change in publication.changes:
            tree = change.to_tree() if hasattr(change, "to_tree") else {}
            row = tree.get("value", {})
            if tree.get("type") == "task" and row.get("id") == task:
                value = row["state"]
                if (
                    value.get("outcome", {}).get("status") == "faulted"
                    or value.get("checkpoint", {}).get("phase") == "blocked"
                ):
                    reached.set()

    return observed


@pytest.mark.parametrize("event", ["fault", "reblock"])
def test_decision_only_replay_after_a_stopped_settlement(
    tmp_path, stores, monkeypatch, event
):
    from pipy_harness.native.durable.session_core import CommitCallback
    from pipy_harness.native.durable.verified_failure import REFERENCE

    async def scenario():
        path, options, record, witness = await original(tmp_path, monkeypatch)
        task = record["attempt"]["task"]
        reached = threading.Event()
        async with await open_durable_product_session(path, **options) as product:
            ack = await product.verify_blocked(task, nonce=NONCE, witness=witness)
            before = counts(tmp_path)

            async def stop(tx, child):
                if event == "fault":
                    raise RuntimeError("settlement interrupted")
                return {
                    "status": "pending",
                    "checkpoint": {
                        "phase": "blocked",
                        "version": 1,
                        "reason": "incompatible",
                        "intent": None,
                        "call": child["input"],
                    },
                }

            unsubscribe = product._session.observe_commits(
                CommitCallback(stopped_observer(task, reached))
            ).detach
            with monkeypatch.context() as patch:
                patch.setattr(verified_settlement, "settle", stop)
                running = asyncio.create_task(product.resume())
                try:
                    assert await asyncio.to_thread(reached.wait, 6)
                finally:
                    unsubscribe()
                    await product.close()
                    await asyncio.gather(running, return_exceptions=True)
        async with await open_durable_product_session(path, **options) as product:
            unchanged = frozen(stores, tmp_path)
            assert (
                await product.verify_blocked(task, nonce=NONCE, witness=witness) == ack
            )
            with pytest.raises(DurableProductError, match="not_supported"):
                await product.adjudicate_interrupted(task, nonce="b" * 32)
            if event == "reblock":
                with pytest.raises(ResolutionError, match="not_supported"):
                    await product.authorize_retry(task, nonce=NONCE)
            assert frozen(stores, tmp_path) == unchanged
            if event == "reblock":

                def version(tx, value):
                    row = tx.task(task).to_tree()
                    row["state"]["checkpoint"]["version"] = value
                    tx.set_task(row)

                await asyncio.to_thread(
                    product._session.commit, lambda tx: version(tx, True)
                )
                with pytest.raises(DurableProductError, match="incompatible"):
                    await product.verify_blocked(task, nonce=NONCE, witness=witness)
                await asyncio.to_thread(
                    product._session.commit, lambda tx: version(tx, 1)
                )

                def unbind(tx):
                    row = tx.task(task).to_tree()
                    del row["memos"][REFERENCE]
                    tx.set_task(row)

                await asyncio.to_thread(product._session.commit, unbind)
                with pytest.raises(DurableProductError, match="incompatible"):
                    await product.verify_blocked(task, nonce=NONCE, witness=witness)
                with pytest.raises(ResolutionError, match="not_supported"):
                    await product.authorize_retry(task, nonce=NONCE)
        assert counts(tmp_path) == before

    asyncio.run(asyncio.wait_for(scenario(), 30))


def test_retry_winning_first_keeps_its_new_attempt(tmp_path, stores, monkeypatch):
    async def scenario():
        path, options, record, witness = await original(tmp_path, monkeypatch)
        task = record["attempt"]["task"]
        before = counts(tmp_path)
        async with await open_durable_product_session(path, **options) as product:
            retry, refused = await asyncio.gather(
                product.authorize_retry(task, nonce=NONCE),
                product.verify_blocked(task, nonce=NONCE, witness=witness),
                return_exceptions=True,
            )
            assert retry.source_task_id == task and retry.new_task_id != task
            assert (
                isinstance(refused, DurableProductError)
                and refused.code == "not_supported"
            )
            saved = await asyncio.to_thread(
                state, product, record["attempt"]["conversation"], task
            )
            assert saved["audit"] is None and not saved["results"]
            assert "verification" not in saved["header"]
        assert counts(tmp_path) == before

    asyncio.run(asyncio.wait_for(scenario(), 30))


def test_empty_incarnation_binds_pending_replay(tmp_path, stores, monkeypatch):
    async def scenario():
        path, options, record, witness = await original(tmp_path, monkeypatch)
        task = record["attempt"]["task"]
        async with await open_durable_product_session(path, **options) as product:

            def create_empty(tx):
                tx.doc(RECEIPT_DOC, task_id=task)

            def replace_empty(tx):
                tx.retire_doc(RECEIPT_DOC, task_id=task)
                create_empty(tx)

            await asyncio.to_thread(product._session.commit, create_empty)
            ack = await product.verify_blocked(task, nonce=NONCE, witness=witness)
            assert (
                await product.verify_blocked(task, nonce=NONCE, witness=witness) == ack
            )
            await asyncio.to_thread(product._session.commit, replace_empty)
            unchanged = frozen(stores, tmp_path)
            with pytest.raises(DurableProductError, match="incompatible"):
                await product.verify_blocked(task, nonce=NONCE, witness=witness)
            assert frozen(stores, tmp_path) == unchanged

    asyncio.run(asyncio.wait_for(scenario(), 30))


def test_another_entry_claiming_the_settled_slot_invalidates_replay(
    tmp_path, stores, monkeypatch
):
    async def scenario():
        path, options, record, witness = await original(tmp_path, monkeypatch)
        cid, task = (record["attempt"][key] for key in ("conversation", "task"))
        async with await open_durable_product_session(path, **options) as product:
            await product.verify_blocked(task, nonce=NONCE, witness=witness)
            assert (await product.resume()).inspection.outcome == "completed"
            saved = await asyncio.to_thread(state, product, cid, task)
            (entry,) = saved["results"]
            # Another writer claims the exact original call, without owning its child.
            draft = {k: entry[k] for k in ("kind", "model", "data")}
            await asyncio.to_thread(
                product._session.commit, lambda tx: tx.append_entry(cid, draft)
            )
            unchanged = frozen(stores, tmp_path)
            with pytest.raises(DurableProductError, match="incompatible"):
                await product.verify_blocked(task, nonce=NONCE, witness=witness)
            assert (await product.inspect(task)).compatibility == "unsupported"
            assert frozen(stores, tmp_path) == unchanged

    asyncio.run(asyncio.wait_for(scenario(), 30))


def test_reblocked_nonce_memo_without_its_audit_stays_held(
    tmp_path, stores, monkeypatch
):
    from pipy_harness.native.durable.historical_evidence import VERIFICATION

    async def scenario():
        path, options, record, witness = await original(tmp_path, monkeypatch)
        task = record["attempt"]["task"]
        async with await open_durable_product_session(path, **options) as product:
            await product.verify_blocked(task, nonce=NONCE, witness=witness)

            def lose_audit(tx):
                row = tx.task(task).to_tree()
                checked = row["state"]["checkpoint"]
                frame = {
                    "phase": "blocked",
                    "version": 1,
                    "reason": "incompatible",
                    "intent": None,
                    "call": checked["failure"]["call"],
                }
                tx.set_task(
                    {**row, "state": {"status": "pending", "checkpoint": frame}}
                )
                tx.retire_doc(
                    VERIFICATION, conversation_id=row["conversationId"], key=NONCE
                )

            await asyncio.to_thread(product._session.commit, lose_audit)
            unchanged = frozen(stores, tmp_path)
            with pytest.raises(ResolutionError, match="incompatible"):
                await product.authorize_retry(task, nonce=NONCE)
            with pytest.raises(DurableProductError, match="incompatible"):
                await product.verify_blocked(task, nonce=NONCE, witness=witness)
            assert frozen(stores, tmp_path) == unchanged

    asyncio.run(asyncio.wait_for(scenario(), 30))


def test_pending_replay_requires_its_run_to_still_own_the_attempt(
    tmp_path, stores, monkeypatch
):
    async def scenario():
        path, options, record, witness = await original(tmp_path, monkeypatch)
        task = record["attempt"]["task"]
        async with await open_durable_product_session(path, **options) as product:
            await product.verify_blocked(task, nonce=NONCE, witness=witness)
            await asyncio.to_thread(intervene, product._session, "submission", record)
            unchanged = frozen(stores, tmp_path)
            with pytest.raises(DurableProductError, match="incompatible"):
                await product.verify_blocked(task, nonce=NONCE, witness=witness)
            assert frozen(stores, tmp_path) == unchanged

    asyncio.run(asyncio.wait_for(scenario(), 30))


@pytest.mark.parametrize(
    "damaged", [None, {"source": "effect", "id": "missing-digest"}]
)
def test_unreadable_stored_proposal_is_not_a_nonce_conflict(
    tmp_path, stores, monkeypatch, damaged
):
    from pipy_harness.native.durable.historical_evidence import VERIFICATION

    async def scenario():
        path, options, record, witness = await original(tmp_path, monkeypatch)
        task = record["attempt"]["task"]
        async with await open_durable_product_session(path, **options) as product:
            await product.verify_blocked(task, nonce=NONCE, witness=witness)

            def corrupt(tx):
                audit = tx.doc(
                    VERIFICATION,
                    conversation_id=record["attempt"]["conversation"],
                    key=NONCE,
                    seed=None,
                )
                audit["proposal"] = {"task_id": task, "witness": damaged}

            await asyncio.to_thread(product._session.commit, corrupt)
            unchanged = frozen(stores, tmp_path)
            with pytest.raises(DurableProductError, match="incompatible"):
                await product.verify_blocked(task, nonce=NONCE, witness=witness)
            assert frozen(stores, tmp_path) == unchanged

    asyncio.run(asyncio.wait_for(scenario(), 30))
