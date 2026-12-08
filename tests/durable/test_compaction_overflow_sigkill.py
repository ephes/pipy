"""DE29f2: SIGKILL around the overflow compaction (design decision 8).

A product store holds three turns and a pending input. A child process owns
the SQLite store, resumes the product with ``pi.compaction`` registered;
the generation's request overflows, and the child dies with SIGKILL at the
commit that appends the overflowing answer, creates the compaction and
makes the generation wait (``overflow``), while the compaction's summarizer
answers (``request``), or at the commit that appends the summary
(``place``); the commit cuts land inside the transaction before COMMIT or
after it. Each kill hook blocks after the kill, so the cut is
deterministic.

A cut before the overflow commit leaves the answer unclassified, so the
reopened generation charges the cut-off attempt and requests again (as for
any answer cut before its classifying commit, Pi spec §8.3); that request
overflows again and compacts. The reopened store creates the compaction
once, resends the summarizer request once after a cut before the appending
commit and never after it, appends one summary, and sends the generation's
retry once, after the summary.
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
from test_compaction_overflow import ENABLED, SUMMARY, Scripted, overflow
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
from generation_support import SPEC
from test_compaction_overflow import ENABLED, Scripted, overflow
from test_product_session import profile
from pipy_harness import durable_product_api as api
from pipy_harness.native.durable import sqlite
from pipy_harness.native.durable.agent_settings import HarnessSettings
from pipy_harness.native.durable.compaction_task import define_compaction
root, cut = Path(sys.argv[1]), sys.argv[2]
point, _, side = cut.partition("-")

def die():
    os.kill(os.getpid(), signal.SIGKILL)
    # Remain here until the kernel delivers the signal, so a cut before
    # COMMIT can never commit under load.
    threading.Event().wait(10)
    raise AssertionError("SIGKILL was not delivered")

def barrier(connection):
    for (raw,) in connection.execute("SELECT record FROM tasks"):
        row = sqlite._decode(raw)
        if row["kind"] != "pi.compaction":
            continue
        if point == "overflow" or row["state"]["status"] == "terminal":
            die()

def log(event):
    with (root / "effects").open("a") as effects:
        effects.write(json.dumps(event) + "\n")
        effects.flush()
        os.fsync(effects.fileno())

class Logged(Scripted):
    def post_json(self, url, **kwargs):
        log("generation")
        return super().post_json(url, **kwargs)

if point != "request":
    setattr(sqlite, "_" + side + "_commit", barrier)
summarizer = Summarizer(effects=root / "effects", on_request=die if point == "request" else None)
task = define_compaction(
    SPEC,
    auth_path=root / "auth.json",
    env={},
    runtime_api_key="fixture-key",
    http_client=summarizer,
    settings=HarnessSettings(compaction=dict(ENABLED)),
    queue_modes=("one-at-a-time", "one-at-a-time"),
)
real, support = api.TaskScheduler, api.InspectionSupport
# In place of the product's own definition (DE29h).
own = lambda definitions: (*(d for d in definitions if d.name != "pi.compaction"), task)
api.TaskScheduler = lambda session, definitions, **kw: real(session, own(definitions), **kw)
api.InspectionSupport = lambda definitions: support(own(definitions))
wire = Logged()
wire.arm(overflow())

async def main():
    p = await api.open_durable_product_session(
        root / "cuts.sqlite", workspace=root, profile=profile(root, wire), tools={}
    )
    await p.resume()

asyncio.run(main())
raise AssertionError("missing cut")
"""


async def prepared(path: Path) -> int:
    """Three turns, then a pending input."""
    async with await api.create_durable_product_session(
        path, workspace=path.parent, profile=profile(path.parent, Wire()), tools={}
    ) as p:
        for label in ("1", "2", "3"):
            await p.submit(text(f"u{label}", 100))
            await p.resume()
        return int((await p.submit(text("u4", 100))).submission_id)


def rows(path: Path) -> list[dict[str, Any]]:
    storage = open_sqlite_storage(str(path), mode="open")
    try:
        return [row.to_tree() for row in storage.scan_tasks(TaskQuery({}), 100).items]
    finally:
        storage.close()


@pytest.mark.parametrize(
    "cut",
    ["overflow-before", "overflow-after", "request", "place-before", "place-after"],
)
def test_one_compaction_one_resend_and_one_retry_per_cut(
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
    sent = [json.loads(line) for line in effects.read_text().splitlines()]
    # The generation's request overflowed once; the summarizer was asked
    # only after the overflow commit.
    first = cut.startswith("overflow")
    assert sent == (["generation"] if first else ["generation", "request"])
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    found = rows(path)
    created = [row for row in found if row["kind"] == "pi.compaction"]
    assert len(created) == (0 if cut == "overflow-before" else 1)
    [generation] = [
        row
        for row in found
        if row["kind"] == "pi.generation" and row["state"]["status"] != "terminal"
    ]
    for row in created:
        assert row["owner"] == generation["id"]
        assert (row["background"], row["input"]) == (False, {"reason": "overflow"})
        terminal = row["state"]["status"] == "terminal"
        assert terminal is (cut == "place-after")
    if cut == "overflow-before":
        assert generation["state"]["checkpoint"]["phase"] == "request"
    elif cut != "place-after":
        assert generation["state"]["status"] == "waiting"
        assert generation["state"]["checkpoint"]["compacted"] == created[0]["id"]

    product = Product(tmp_path, monkeypatch)
    product.policy = cast(Any, lambda: HarnessSettings(compaction=dict(ENABLED)))
    if created and cut != "place-after":
        # The product refuses a live compaction (it registers none yet,
        # DE29g/DE42): a plain scheduler finishes the cut compaction first,
        # which wakes its generation, as the DE29e/f1 cuts do.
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
        wire = Scripted()
        if cut == "overflow-before":
            # The cut-off attempt's request again: it overflows again.
            wire.arm(overflow())
        async with await api.open_durable_product_session(
            path, workspace=tmp_path, profile=profile(tmp_path, wire), tools={}
        ) as p:
            assert (await p.resume()).inspection.outcome == "completed"
            seen = await state(p)
            assert seen["submissions"][sid]["status"] == "done"
            # The retry once in total, after the summary (after the request
            # the cut left unclassified, for a cut before the overflow commit).
            assert len(wire.calls) == (2 if cut == "overflow-before" else 1)
            assert "SUMMARY" in json.dumps(wire.calls[-1][1]["body"])
            # The summarizer request once per cut: one resend after a cut
            # before the appending commit, none after it.
            resent = 0 if cut == "place-after" else 1
            assert len(product.summarizer.calls) == resent
            kinds = [k for _, k, _ in seen["trace"]]
            assert kinds.count("pi.compaction") == 1
            assert kinds[-3:] == ["pi.assistant", "pi.compaction", "pi.assistant"]
            assert seen["trace"][-2][2] == (SUMMARY,)
            assert seen["live"] == {}

    asyncio.run(asyncio.wait_for(reopened(), 30))
    [row] = [row for row in rows(path) if row["kind"] == "pi.compaction"]
    assert created == [] or row["id"] == created[0]["id"]
