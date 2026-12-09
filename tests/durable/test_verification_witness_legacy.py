"""The keyless B journal binds even though its product predates request IDs."""

import json
import subprocess
import sys
from pathlib import Path

import pytest
from c2_historical_join_support import PINS, graph, minimal_env
from historical_evidence_support import mirror
from interrupted_cut_support import archived_git_source
from test_verification_witness import export
from tool_support import counts

from pipy_harness.native.durable.adjudication_policy import capture
from pipy_harness.native.durable.product_binding import header
from pipy_harness.native.durable.recovery_catalog import RecoveryCatalog
from pipy_harness.native.durable.resolution_values import ResolutionError
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.verification_witness import bind_witness, read_witness

# Install an observer at B's *actual* final pre-intent refusal. The source
# retains the seed entry at that time, before any current reader sees the DB.
RECORD_REJECTION = """
import hashlib, json, os, sys
from pathlib import Path
src = Path(os.environ["HIST_SOURCE"])
sys.path[:0] = [str(src / "src"), str(src / "tests"), str(src / "tests/durable")]
from pipy_harness.native.durable.tool_execution import _Tool
from pipy_harness.native.durable.canonical_codec import encode_canonical
from pipy_harness.durable_product_api import DurableProductSession
started = DurableProductSession.submit
block = _Tool.block
async def submit(self, *args, **kwargs):
    global admission
    admission = await started(self, *args, **kwargs)
    return admission
async def rejected(self, runtime, previous, final, reason, call):
    assert previous == {"phase":"call"} and final is None and reason == "incompatible"
    async def observe(tx, row):
        model = await tx.model_tool_call()
        entry = next(e for e in raw()["entries"] if e["id"] == admission.entry_id)
        digest = hashlib.sha256(json.dumps(encode_canonical(entry), ensure_ascii=True,
                                separators=(",",":")).encode("ascii")).hexdigest()
        attempt = dict(store=str(ROOT / "product.sqlite"), workspace=str(ROOT),
                       root=admission.generation_task_id, initial_entry=admission.entry_id,
                       initial_digest=digest, request_id=None, conversation=runtime.conversation_id,
                       parent=row["owner"], task=runtime.task_id, assistant=call["assistant"],
                       call_id=call["callId"], tool=model.call.tool_name, key=None)
        with (ROOT / "original-journal.json").open("x") as f:
            json.dump(dict(source="journal", id="B-1", state="rejected_before_dispatch",
                           attempt=attempt), f)
    await runtime.commit(observe)
    await block(self, runtime, previous, final, reason, call)
DurableProductSession.submit = submit
_Tool.block = rejected
"""


def test_b_original_rejection_binds_the_committed_seed_without_a_request_id(tmp_path):
    source = tmp_path / "source"
    archived_git_source(source, *PINS["B"], ("src", "tests"))
    actor = Path(__file__).with_name("c2_historical_actor.py").read_text()
    subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            RECORD_REJECTION + actor,
            str(tmp_path),
            "B",
            "produce",
            "preintent",
        ],
        env={**minimal_env(tmp_path), "HIST_SOURCE": str(source)},
        cwd=source,
        check=True,
        timeout=30,
        stdout=subprocess.DEVNULL,
    )
    row = json.loads((tmp_path / "original-journal.json").read_text())
    path = tmp_path / "product.sqlite"
    before = graph(tmp_path)
    assert counts(tmp_path)["calls"] == 0
    for storage in (
        mirror(path, before),
        open_sqlite_storage(str(path), mode="open", schema_policy="validate_current"),
    ):
        session = Session(storage)
        try:

            def check(record):
                witness = read_witness(export(tmp_path / "export.json", record))

                def read():
                    actual = header(storage, path, tmp_path)
                    return bind_witness(
                        storage,
                        capture(storage, row["attempt"]["task"], actual),
                        RecoveryCatalog.capture(actual, actual["tools"]),
                        witness,
                    )

                return session.read_on_line(read)

            assert check(row) == "not_applied"
            with pytest.raises(ResolutionError):
                check(
                    {**row, "attempt": {**row["attempt"], "initial_digest": "0" * 64}}
                )
        finally:
            session.close()
    assert graph(tmp_path) == before
    assert counts(tmp_path)["calls"] == 0
