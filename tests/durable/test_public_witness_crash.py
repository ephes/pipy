"""Kill the writer at actual SQLite commits and repeat the same public proposal."""

import asyncio
import os
import signal
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest
from test_public_witness import original
from tool_support import counts
from verify_blocked_support import NONCE, state, stored_marker

from pipy_harness.native.durable.sqlite import _decode
from pipy_harness.sdk import open_durable_product_session

KILL = r"""
import asyncio, os, signal, sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from test_product_session import profile, tools
from tool_support import CountedWire, InfrastructureFailureFirst
from pipy_harness.native.durable import sqlite
from pipy_harness.sdk import open_durable_product_session
root, task, nonce, cut = Path(sys.argv[2]), int(sys.argv[3]), sys.argv[4], sys.argv[5]
async def run():
    async with await open_durable_product_session(
        root / "product.sqlite", workspace=root,
        profile=profile(root, CountedWire(root, ("keyed",))),
        tools=tools(root, port_type=InfrastructureFailureFirst)) as product:
        def stop(db):
            child = sqlite._decode(db.execute(
                "SELECT record FROM tasks WHERE id=?", (task,)
            ).fetchone()[0])["state"]
            frame = child.get("checkpoint", {})
            if cut.startswith("decision"):
                hit = child["status"] == "pending" and frame.get("nonce") == nonce
            elif cut == "reservation":
                hit = child["status"] == "running" and frame.get("nonce") == nonce
            else:
                hit = child.get("outcome", {}).get("status") == "failed"
                if hit:
                    entry = db.execute("SELECT record FROM entries WHERE id=?",
                        (child["outcome"]["result"]["entryId"],)).fetchone()
                    hit = "nativeVerifiedFailure" in sqlite._decode(entry[0])["data"]
            if hit:
                (root / "kill-fired").write_text(cut)
                os.kill(os.getpid(), signal.SIGKILL)
                threading.Event().wait(10)
                raise AssertionError("SIGKILL was not delivered")
        if not cut.startswith("decision"):
            await product.verify_blocked(task, nonce=nonce, witness=root / "witness.json")
        setattr(sqlite, "_before_commit" if cut.endswith("before") else "_after_commit", stop)
        if cut.startswith("decision"):
            await product.verify_blocked(task, nonce=nonce, witness=root / "witness.json")
        else:
            await product.resume()
asyncio.run(run())
"""


@pytest.mark.parametrize(
    "cut",
    ["decision-before", "decision-after", "reservation", "entry-before", "entry-after"],
)
def test_witness_process_death_and_two_cold_reopens(tmp_path, monkeypatch, cut):
    path, options, record, witness = asyncio.run(
        original(tmp_path, monkeypatch, "effect")
    )
    cid, task = (record["attempt"][key] for key in ("conversation", "task"))
    original_counts = counts(tmp_path)
    process = subprocess.run(
        [
            sys.executable,
            "-c",
            KILL,
            str(Path(__file__).parent),
            str(tmp_path),
            str(task),
            NONCE,
            cut,
        ],
        timeout=30,
        check=False,
        env=os.environ.copy(),
    )
    assert process.returncode == -signal.SIGKILL
    assert (tmp_path / "kill-fired").read_text() == cut
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        child = _decode(
            db.execute("SELECT record FROM tasks WHERE id=?", (task,)).fetchone()[0]
        )
        assert (
            child["state"]["status"]
            == {
                "decision-before": "pending",
                "decision-after": "pending",
                "reservation": "running",
                "entry-before": "running",
                "entry-after": "terminal",
            }[cut]
        )
        audit_count = "SELECT count(*) FROM documents WHERE kind=?"
        assert db.execute(
            audit_count, ('"pipy.operator.verification"',)
        ).fetchone() == (int(cut != "decision-before"),)
    assert stored_marker(path) == (None if cut == "decision-before" else 1)
    assert counts(tmp_path) == original_counts

    async def reopen():
        for _ in range(2):
            async with await open_durable_product_session(path, **options) as product:
                assert (
                    await product.verify_blocked(task, nonce=NONCE, witness=witness)
                ).decision == "applied"
                finished = await product.resume()
                assert finished.inspection.outcome == "completed"
                assert len(finished.completed.usage.thaw()["settlements"]) == 2
                settled = await asyncio.to_thread(state, product, cid, task)
                (entry,) = settled["results"]
                assert (
                    settled["task"]["state"]["outcome"]["result"]["entryId"]
                    == entry["id"]
                )
                assert entry["data"]["nativeVerifiedFailure"]["decision"] == "applied"
                assert (
                    await product.verify_blocked(task, nonce=NONCE, witness=witness)
                ).decision == "applied"

    asyncio.run(asyncio.wait_for(reopen(), 30))
    assert counts(tmp_path) == {
        **original_counts,
        "providers": original_counts["providers"] + 1,
    }
