"""DE29e: SIGKILL around the background threshold compaction (spec
decision 8).

A product store holds three turns and a pending large input above the
background threshold. A child process owns the SQLite store, resumes the
product with ``pi.compaction`` registered, and dies with SIGKILL at the
commit that ends the generation's preparation and creates the compaction,
inside the transaction before COMMIT (``before``) or after it (``after``),
or while the compaction's summarizer answers (``request``). Each kill hook
blocks after the kill, so the cut is deterministic. The reopened product
creates the compaction exactly once (a cut before the preparation commit
prepares again; one after it finds the compaction), sends each paid request
once in total (the summarizer request is resent once after a cut during it,
and the generation request is never sent twice), and places one summary.
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from typing import Any, cast

import pytest
from compaction_task_support import Tracker, text
from generation_support import Wire
from sqlite_child_support import PRELUDE
from test_compaction_busy import Product
from test_compaction_threshold import BACKGROUND, LARGE, SUMMARY
from test_inbox_boundaries import state
from test_product_session import profile

from pipy_harness import durable_product_api as api
from pipy_harness.native.durable.agent_settings import HarnessSettings
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import TaskQuery

KEYS = ("HOME", "XDG_STATE_HOME", "PIPY_CONFIG_HOME", "PIPY_AUTH_DIR")

CHILD = r"""
import asyncio, signal, threading
from pathlib import Path
from compaction_task_support import Summarizer
from generation_support import Wire
from test_compaction_threshold import BACKGROUND
from test_product_session import profile
from pipy_harness import durable_product_api as api
from pipy_harness.native.durable import sqlite
from pipy_harness.native.durable.agent_settings import HarnessSettings
from pipy_harness.native.durable.compaction_task import define_compaction
from generation_support import SPEC
root, cut = Path(sys.argv[1]), sys.argv[2]

def die():
    os.kill(os.getpid(), signal.SIGKILL)
    # Remain here until the kernel delivers the signal, so a cut before
    # COMMIT can never commit under load.
    threading.Event().wait(10)
    raise AssertionError("SIGKILL was not delivered")

def barrier(connection):
    for (raw,) in connection.execute("SELECT record FROM tasks"):
        if sqlite._decode(raw)["kind"] == "pi.compaction":
            die()

def log(event):
    with (root / "effects").open("a") as effects:
        effects.write(json.dumps(event) + "\n")
        effects.flush()
        os.fsync(effects.fileno())

class Logged(Wire):
    def post_json(self, url, **kwargs):
        log("generation")
        return super().post_json(url, **kwargs)

if cut != "request":
    setattr(sqlite, "_" + cut + "_commit", barrier)
summarizer = Summarizer(effects=root / "effects", on_request=die if cut == "request" else None)
task = define_compaction(
    SPEC,
    auth_path=root / "auth.json",
    env={},
    runtime_api_key="fixture-key",
    http_client=summarizer,
    settings=HarnessSettings(compaction=dict(BACKGROUND)),
    queue_modes=("one-at-a-time", "one-at-a-time"),
)
real, support = api.TaskScheduler, api.InspectionSupport
# In place of the product's own definition (DE29h).
own = lambda definitions: (*(d for d in definitions if d.name != "pi.compaction"), task)
api.TaskScheduler = lambda session, definitions, **kw: real(session, own(definitions), **kw)
api.InspectionSupport = lambda definitions: support(own(definitions))

async def main():
    p = await api.open_durable_product_session(
        root / "cuts.sqlite", workspace=root, profile=profile(root, Logged()), tools={}
    )
    await p.resume()

asyncio.run(main())
raise AssertionError("missing cut")
"""


async def prepared(path: Path) -> int:
    """Three turns, then a pending input above the background threshold."""
    async with await api.create_durable_product_session(
        path, workspace=path.parent, profile=profile(path.parent, Wire()), tools={}
    ) as p:
        for label in ("1", "2", "3"):
            await p.submit(text(f"u{label}", 100))
            await p.resume()
        return (await p.submit(text("u4", LARGE))).submission_id


def compactions(path: Path) -> list[dict[str, Any]]:
    storage = open_sqlite_storage(str(path), mode="open")
    try:
        rows = [row.to_tree() for row in storage.scan_tasks(TaskQuery({}), 100).items]
    finally:
        storage.close()
    return [row for row in rows if row["kind"] == "pi.compaction"]


@pytest.mark.parametrize("cut", ["before", "after", "request"])
def test_one_compaction_and_one_paid_request_per_cut(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cut: str
) -> None:
    for name in KEYS:
        monkeypatch.setenv(name, str(tmp_path / name))
    path = tmp_path / "cuts.sqlite"
    sid = asyncio.run(asyncio.wait_for(prepared(path), 30))

    child = subprocess.run(
        [sys.executable, "-I", "-c", PRELUDE + CHILD, str(tmp_path), cut],
        capture_output=True,
        timeout=30,
        env={key: os.environ[key] for key in KEYS},
    )
    assert child.returncode == -signal.SIGKILL, child.stderr.decode()
    effects = tmp_path / "effects"
    sent = (
        [json.loads(line) for line in effects.read_text().splitlines()]
        if effects.exists()
        else []
    )
    # The generation's request precedes the summarizer's (one phase at a
    # time, the older task first); a cut at the preparation commit sends
    # neither.
    assert sent == (["generation", "request"] if cut == "request" else [])
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    created = compactions(path)
    assert len(created) == (0 if cut == "before" else 1)
    for row in created:
        assert row["state"]["status"] != "terminal"
        assert (row["background"], row["input"]) == (True, {"reason": "threshold"})

    product = Product(tmp_path, monkeypatch)
    product.policy = cast(Any, lambda: HarnessSettings(compaction=dict(BACKGROUND)))
    if created:
        # The product refuses a live task it does not own (it registers no
        # compaction yet, DE29g/DE42): a plain scheduler finishes the cut
        # compaction first, as the DE29c cuts do.
        session = Session(open_sqlite_storage(str(path), mode="open"))
        try:
            tracker = Tracker(session)
            scheduler = TaskScheduler(session, [product.task])
            scheduler.open()
            scheduler.resume()
            assert tracker.wait(created[0]["id"])["outcome"]["status"] == "completed"
        finally:
            session.close(timeout=10)

    async def reopened() -> None:
        wire = Wire()
        async with await api.open_durable_product_session(
            path, workspace=tmp_path, profile=profile(tmp_path, wire), tools={}
        ) as p:
            assert (await p.resume()).inspection.outcome == "completed"
            seen = await state(p)
            assert seen["submissions"][sid]["status"] == "done"
            # Each paid request once in total across the cut.
            assert len(wire.calls) == (0 if cut == "request" else 1)
            assert len(product.summarizer.calls) == 1
            kinds = [k for _, k, _ in seen["trace"]]
            assert kinds.count("pi.compaction") == 1
            assert seen["trace"][-1][1:] == ("pi.compaction", (SUMMARY,))
            assert seen["live"] == {}

    asyncio.run(asyncio.wait_for(reopened(), 30))
    [row] = compactions(path)
    assert created == [] or row["id"] == created[0]["id"]
    assert row["state"]["outcome"]["status"] == "completed"
