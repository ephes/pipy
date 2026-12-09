"""DE13e: the witness-free ``verify_blocked`` migrates a supported stored receipt.

Every state-machine case runs on Memory and SQLite (fresh Session and owner
over the retained storage). Process death and the archived historical store
need SQLite. The receipt controls are typed controls over a current hold.
"""

import asyncio
import json
import os
import signal
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest
from adjudication_sdk_support import cli
from c2_historical_join_support import actor, historical_sources
from test_product_session import profile, tools
from tool_support import CountedWire, InfrastructureFailureFirst, counts
from verify_blocked_support import (
    NONCE,
    frozen,
    held,
    install_backend,
    keyed_calls,
    receipt_material,
    revisions,
    state,
    stored_marker,
    tool_messages,
)

from pipy_harness.native.durable.resolution_values import ResolutionError
from pipy_harness.native.durable.tool_execution import RECEIPT_DOC
from pipy_harness.sdk import DurableProductError, open_durable_product_session

MIGRATED = ["keyed-receipt", "keyed-receipt-intentless", "null-intent-memo"]
MIGRATED += ["corrupt-progress"]


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        path = tmp_path / "private" / name
        path.mkdir(parents=True, exist_ok=True)
        monkeypatch.setenv(name, str(path))


@pytest.fixture(params=["memory", "sqlite"])
def backends(monkeypatch, request):
    """Fresh Session and owner per reopen, over retained Memory or SQLite."""
    return install_backend(monkeypatch, request.param)


def opened(root, registry=None, *, names=("keyed", "later"), auth=True):
    return open_durable_product_session(
        root / "product.sqlite",
        workspace=root,
        profile=profile(root, CountedWire(root, names)) if auth else None,
        tools=tools(root, port_type=InfrastructureFailureFirst)
        if registry is None
        else registry,
    )


@pytest.mark.parametrize("name", MIGRATED)
def test_receipt_migration_preserves_the_winner_and_settles_once(
    tmp_path, backends, name
):
    async def scenario():
        cid, task_id = await held(tmp_path, name)
        before = counts(tmp_path)
        async with await opened(tmp_path) as product:
            found, record = await asyncio.to_thread(
                receipt_material, product, cid, task_id
            )
            kept = revisions(backends, tmp_path, record["id"])
            ack = await product.verify_blocked(task_id, nonce=NONCE)
            assert ack.to_tree() == {"task_id": task_id, "decision": "receipt"}
            # The first winner is preserved byte for byte, revisions included.
            assert await asyncio.to_thread(receipt_material, product, cid, task_id) == (
                found,
                record,
            )
            assert revisions(backends, tmp_path, record["id"]) == kept
            after = await asyncio.to_thread(state, product, cid, task_id)
            assert after["task"]["state"] == {
                "status": "pending",
                "checkpoint": {
                    "phase": "settle",
                    "version": 1,
                    "key": found["value"]["key"],
                },
            }
            assert after["header"]["verification"] == 1
            assert after["audit"]["value"]["decision"] == "receipt"
            assert after["results"] == [
                r for r in after["results"] if r.get("byTaskId") != task_id
            ]
            assert counts(tmp_path) == before
            # Same nonce replays; another task is a conflict; no second decision.
            unchanged = frozen(backends, tmp_path)
            assert await product.verify_blocked(task_id, nonce=NONCE) == ack
            with pytest.raises(DurableProductError, match="conflict"):
                await product.verify_blocked(task_id + 1, nonce=NONCE)
            with pytest.raises(DurableProductError, match="not_supported"):
                await product.verify_blocked(task_id, nonce="f" * 32)
            # C2 consults both decision families, and the other way round.
            with pytest.raises(DurableProductError, match="not_supported"):
                await product.adjudicate_interrupted(task_id, nonce="f" * 32)
            # Retry keeps its ANY-receipt fence: no new attempt for this task.
            with pytest.raises(ResolutionError, match="not_supported"):
                await product.authorize_retry(task_id, nonce="d" * 32)
            assert frozen(backends, tmp_path) == unchanged
            result = await product.resume()
            assert result.status == "terminal", result.inspection
            assert result.inspection.outcome == "completed"
            settled = await asyncio.to_thread(state, product, cid, task_id)
            mine = [r for r in settled["results"] if r.get("byTaskId") == task_id]
            assert len(mine) == 1
            assert settled["task"]["state"]["status"] == "terminal"
            assert await product.verify_blocked(task_id, nonce=NONCE) == ack
        # One original keyed call; the next request carries the result once.
        assert keyed_calls(tmp_path) == 1
        assert counts(tmp_path)["providers"] == before["providers"] + 1
        assert calls_in(tool_messages(tmp_path)[-1]) == ["call:0", "call:1"]
        async with await opened(tmp_path, auth=False) as product:
            assert await product.verify_blocked(task_id, nonce=NONCE) == ack
            with pytest.raises(DurableProductError, match="profile_required"):
                await product.verify_blocked(task_id, nonce="f" * 32)

    asyncio.run(asyncio.wait_for(scenario(), 30))


HELD = {
    "null-intent-no-memo": "receipt_held_needs_repair",
    "null-intent-wrong-key": "receipt_held_needs_repair",
    "null-intent-prepared-frame": "receipt_held_needs_repair",
    "differing-frame-intent": "receipt_held_needs_repair",
    "malformed": "receipt_held_needs_repair",
    "newer-empty": "receipt_held_needs_repair",
    "empty": "not_supported",
    "empty-intentless": "not_supported",
    "absent-keyless": "not_supported",
}


@pytest.mark.parametrize("name", sorted(HELD))
def test_held_or_unsupported_evidence_refuses_without_writes(tmp_path, backends, name):
    async def scenario():
        _, task_id = await held(tmp_path, name)
        before = counts(tmp_path)
        # The keyless control's saved catalog is the original one.
        async with await opened(tmp_path) as product:
            unchanged = frozen(backends, tmp_path)
            with pytest.raises(DurableProductError, match=HELD[name]):
                await product.verify_blocked(task_id, nonce=NONCE)
            # Only a local export path can supply a witness.
            with pytest.raises(DurableProductError, match="not_supported"):
                await product.verify_blocked(task_id, nonce=NONCE, witness={})
            assert (await product.resume()).status == "held"
            assert frozen(backends, tmp_path) == unchanged
        assert counts(tmp_path) == before

    asyncio.run(asyncio.wait_for(scenario(), 30))


@pytest.mark.parametrize("shape", ["alone", "beside"])
def test_terminate_receipt_under_a_changed_catalog_refuses_then_settles_once(
    tmp_path, backends, shape
):
    # Beside: the earlier call ``later`` has its recorded nonterminating result.
    names = ("keyed",) if shape == "alone" else ("later", "keyed")

    async def scenario():
        cid, task_id = await held(tmp_path, "terminate", names=names)
        before = counts(tmp_path)
        saved = tools(tmp_path, port_type=InfrastructureFailureFirst)
        changed = {"keyed": saved["keyed"]}  # "later" is no longer registered
        async with await opened(tmp_path, changed, names=names) as product:
            unchanged = frozen(backends, tmp_path)
            with pytest.raises(DurableProductError, match="incompatible"):
                await product.verify_blocked(task_id, nonce=NONCE)
            with pytest.raises(DurableProductError, match="incompatible"):
                await product.adjudicate_interrupted(task_id, nonce=NONCE)
            assert frozen(backends, tmp_path) == unchanged
        async with await opened(tmp_path, saved, names=names) as product:
            ack = await product.verify_blocked(task_id, nonce=NONCE)
            assert ack.decision == "receipt"
        # The resume preflight applies the same predicate to the settle.
        async with await opened(tmp_path, changed, names=names) as product:
            unchanged = frozen(backends, tmp_path)
            with pytest.raises(DurableProductError, match="incompatible"):
                await product.resume()
            assert frozen(backends, tmp_path) == unchanged
        async with await opened(tmp_path, saved, names=names) as product:
            result = await product.resume()
            assert result.status == "terminal", result.inspection
            settled = await asyncio.to_thread(state, product, cid, task_id)
            assert [r for r in settled["results"] if r.get("byTaskId") == task_id]
            assert (
                len([r for r in settled["results"] if r.get("byTaskId") == task_id])
                == 1
            )
            assert (await product.resume()).status == "terminal"
        # No tool ran again: the target settles from its stored receipt.
        after = counts(tmp_path)
        assert after["calls"] == before["calls"]
        assert after["applications"] == before["applications"]
        if shape == "alone":
            # The terminating result ends the run: no further provider request.
            assert after["providers"] == before["providers"]
        else:
            assert after["providers"] == before["providers"] + 1
            assert calls_in(tool_messages(tmp_path)[-1]) == ["call:0", "call:1"]

    asyncio.run(asyncio.wait_for(scenario(), 30))


@pytest.mark.parametrize("names", [("keyed",), ("later", "keyed")])
def test_changed_catalog_admits_a_nonterminating_receipt(tmp_path, backends, names):
    """The control: the same changed catalog without ``terminate`` admits."""

    async def scenario():
        _, task_id = await held(tmp_path, "plain", names=names)
        saved = tools(tmp_path, port_type=InfrastructureFailureFirst)
        changed = {"keyed": saved["keyed"]}
        async with await opened(tmp_path, changed, names=names) as product:
            ack = await product.verify_blocked(task_id, nonce=NONCE)
            assert ack.decision == "receipt"

    asyncio.run(asyncio.wait_for(scenario(), 30))


def calls_in(messages):
    """The round's calls, each answered exactly once in this request."""
    assistant = [m for m in messages if m["role"] == "assistant"][-1]
    ids = [call["id"] for call in assistant["tool_calls"]]
    answered = [m["tool_call_id"] for m in messages if m["role"] == "tool"]
    assert sorted(answered) == sorted(ids), (answered, ids)
    return ["call:%d" % ids.index(found) for found in answered]


@pytest.mark.parametrize("name", ["terminate-null-prepared", "output-list"])
def test_a_held_target_receipt_keeps_its_class_under_a_changed_catalog(
    tmp_path, backends, name
):
    """Only a supported winner projects ``terminate``; a held one stays held."""

    async def scenario():
        _, task_id = await held(tmp_path, name, names=("keyed",))
        saved = tools(tmp_path, port_type=InfrastructureFailureFirst)
        changed = {"keyed": saved["keyed"]}
        async with await opened(tmp_path, changed, names=("keyed",)) as product:
            unchanged = frozen(backends, tmp_path)
            with pytest.raises(DurableProductError, match="receipt_held_needs_repair"):
                await product.verify_blocked(task_id, nonce=NONCE)
            assert frozen(backends, tmp_path) == unchanged

    asyncio.run(asyncio.wait_for(scenario(), 30))


@pytest.mark.parametrize("when", ["before", "after"])
def test_null_intent_replay_binds_the_receipt_key_to_the_source_memo(
    tmp_path, backends, when
):
    """A changed memo in the saved audit source is no longer the winner."""
    from pipy_harness.native.durable.historical_evidence import MEMO, VERIFICATION

    async def scenario():
        cid, task_id = await held(tmp_path, "null-intent-memo")
        async with await opened(tmp_path) as product:
            ack = await product.verify_blocked(task_id, nonce=NONCE)
            if when == "after":
                assert (await product.resume()).status == "terminal"
            assert await product.verify_blocked(task_id, nonce=NONCE) == ack

            def change(tx):
                doc = tx.doc(VERIFICATION, conversation_id=cid, key=NONCE, seed=None)
                value = doc.snapshot().thaw()
                value["source"]["memos"][MEMO] = "pipy-tool-" + "5" * 32
                doc.clear()
                doc.update(value)

            await asyncio.to_thread(product._session.commit, change)
            unchanged = frozen(backends, tmp_path)
            with pytest.raises(DurableProductError, match="incompatible"):
                await product.verify_blocked(task_id, nonce=NONCE)
            with pytest.raises(DurableProductError, match="incompatible"):
                await product.verify_blocked(task_id, nonce="f" * 32)
            assert frozen(backends, tmp_path) == unchanged

    asyncio.run(asyncio.wait_for(scenario(), 30))


def test_replay_checks_the_stored_binding_before_decoding_the_receipt(
    tmp_path, backends
):
    """A receipt replaced after the decision refuses replay as incompatible."""

    async def scenario():
        _, task_id = await held(tmp_path, "keyed-receipt")
        async with await opened(tmp_path) as product:
            ack = await product.verify_blocked(task_id, nonce=NONCE)
            assert ack.decision == "receipt"

            def change(tx):
                doc = tx.doc(RECEIPT_DOC, task_id=task_id)
                value = doc.snapshot().thaw()
                value["nativeToolOutput"] = []
                doc.clear()
                doc.update(value)

            await asyncio.to_thread(product._session.commit, change)
            unchanged = frozen(backends, tmp_path)
            with pytest.raises(DurableProductError, match="incompatible"):
                await product.verify_blocked(task_id, nonce=NONCE)
            with pytest.raises(DurableProductError, match="incompatible"):
                await product.adjudicate_interrupted(task_id, nonce="f" * 32)
            assert frozen(backends, tmp_path) == unchanged

    asyncio.run(asyncio.wait_for(scenario(), 30))


KILL = r"""
import asyncio, os, signal, sys, threading
from pathlib import Path
sys.path[:0] = [sys.argv[1]]
from test_product_session import profile, tools
from tool_support import CountedWire, InfrastructureFailureFirst
from pipy_harness.native.durable import sqlite
from pipy_harness.sdk import open_durable_product_session
root, cut = Path(sys.argv[2]), sys.argv[3]
async def run():
    product = await open_durable_product_session(
        root / "product.sqlite", workspace=root,
        profile=profile(root, CountedWire(root)),
        tools=tools(root, port_type=InfrastructureFailureFirst))
    def stop(db):
        # Gate the exact decision transaction: its audit is being written.
        if db.execute("SELECT count(*) FROM documents WHERE kind="
                      "'\"pipy.operator.verification\"'").fetchone()[0] == 0:
            return
        (root / "KILL-FIRED").write_text(cut)
        os.kill(os.getpid(), signal.SIGKILL)
        threading.Event().wait(10)
        raise AssertionError("SIGKILL was not delivered")
    setattr(sqlite, "_" + cut + "_commit", stop)
    await product.verify_blocked(int(sys.argv[4]), nonce=sys.argv[5])
asyncio.run(run())
"""


@pytest.mark.parametrize("cut", ["before", "after"])
def test_process_death_at_the_decision_commit_then_cold_identical_replay(tmp_path, cut):
    cid, task_id = asyncio.run(asyncio.wait_for(held(tmp_path, "keyed-receipt"), 30))
    before = counts(tmp_path)
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            KILL,
            str(Path(__file__).parent),
            str(tmp_path),
            cut,
            str(task_id),
            NONCE,
        ],
        timeout=30,
        env={**os.environ, "PIPY_TEST_WORKERS": "0"},
        check=False,
    )
    assert result.returncode == -signal.SIGKILL
    assert (tmp_path / "KILL-FIRED").read_text() == cut
    with closing(sqlite3.connect(tmp_path / "product.sqlite")) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        audits = (
            "SELECT count(*) FROM documents WHERE kind='\"pipy.operator.verification\"'"
        )
        assert db.execute(audits).fetchone() == (int(cut == "after"),)
    # The header marker commits with the decision, never apart from it.
    assert stored_marker(tmp_path / "product.sqlite") == (1 if cut == "after" else None)

    async def replay():
        async with await opened(tmp_path, auth=cut == "before") as product:
            ack = await product.verify_blocked(task_id, nonce=NONCE)
            assert ack.to_tree() == {"task_id": task_id, "decision": "receipt"}
            assert await product.verify_blocked(task_id, nonce=NONCE) == ack
        async with await opened(tmp_path) as product:
            assert (await product.resume()).status == "terminal"
            settled = await asyncio.to_thread(state, product, cid, task_id)
            assert (
                len([r for r in settled["results"] if r.get("byTaskId") == task_id])
                == 1
            )

    asyncio.run(asyncio.wait_for(replay(), 30))
    with closing(sqlite3.connect(tmp_path / "product.sqlite")) as db:
        assert db.execute(audits).fetchone() == (1,)
    assert keyed_calls(tmp_path) == 1 and counts(tmp_path)["calls"] >= before["calls"]


def test_cli_verify_blocked_ack_refusal_and_authfree_replay(tmp_path):
    cid, task_id = asyncio.run(asyncio.wait_for(held(tmp_path, "keyed-receipt"), 30))
    code, out, err, origin = cli(
        tmp_path, "fresh", task_id, NONCE, kind="same", action="verify-blocked"
    )
    assert code == 0 and err == ""
    ack = {
        "format": "pipy-durable-output",
        "version": 1,
        "operation": "verify-blocked",
        "task_id": task_id,
        "decision": "receipt",
    }
    assert json.loads(out) == ack
    code, out, err, origin = cli(
        tmp_path, "replay", task_id, NONCE, action="verify-blocked"
    )
    assert code == 0 and json.loads(out) == ack
    assert origin["profile_constructions"] == []
    code, out, err, _ = cli(
        tmp_path, "second", task_id, "f" * 32, kind="same", action="verify-blocked"
    )
    assert (code, out) == (1, "")
    assert err == "Durable command unavailable: not_supported\n"
    code, out, err, _ = cli(
        tmp_path, "syntax", task_id, "NOT-HEX", kind="same", action="verify-blocked"
    )
    assert code == 2 and out == ""


@pytest.fixture
def pinned(tmp_path_factory, monkeypatch):
    sources = historical_sources(tmp_path_factory.mktemp("de13e-pinned-sources"))
    monkeypatch.setenv("PIPY_C2_HISTORICAL_SOURCE_ROOT", str(sources))
    return sources


def test_genuine_old_v2_receipt_migrates_and_settles_once(tmp_path, pinned):
    """B writes a version 2 receipt; DE12 cannot parse it and blocks intent-less."""
    actor(tmp_path, "B", "produce", "parser")
    actor(tmp_path, "DE12", "recover", "parser")
    before = counts(tmp_path)
    assert before["applications"] == 1

    async def scenario():
        async with await opened(tmp_path, tools(tmp_path)) as product:
            cid = product._header()["conversation"]
            child = next(
                t for t in (await product.inspect()).tasks if t.phase == "blocked"
            )
            found = await asyncio.to_thread(
                receipt_material, product, cid, child.task_id
            )
            assert found[0]["value"]["version"] == 2
            ack = await product.verify_blocked(child.task_id, nonce=NONCE)
            assert ack.decision == "receipt"
            assert (
                await asyncio.to_thread(receipt_material, product, cid, child.task_id)
                == found
            )
        async with await opened(tmp_path, tools(tmp_path)) as product:
            result = await product.resume()
            assert result.status == "terminal", result.inspection
            assert result.inspection.outcome == "completed"
            settled = await asyncio.to_thread(state, product, cid, child.task_id)
            mine = [r for r in settled["results"] if r.get("byTaskId") == child.task_id]
            assert len(mine) == 1 and set(mine[0]["data"]) == {"nativeToolReceipt"}
            assert (await product.resume()).status == "terminal"
        async with await opened(tmp_path, tools(tmp_path), auth=False) as product:
            assert await product.verify_blocked(child.task_id, nonce=NONCE) == ack

    asyncio.run(asyncio.wait_for(scenario(), 60))
    # The migrated call is never invoked again; its sibling runs normally.
    assert keyed_calls(tmp_path) == 1
