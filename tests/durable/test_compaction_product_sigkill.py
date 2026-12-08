"""DE29h: SIGKILL around the paid summarization request of a product
``compact()`` (DE29 spec decision 8).

A child process opens the product store (three turns, the manual policy)
and calls ``compact()``; it dies with SIGKILL while the summarizer answers
(``request``), or at the commit that classifies the answer and places the
summary, inside the transaction before COMMIT (``before``) or after it
(``after``). Each kill hook blocks after the kill, so the cut is
deterministic. The reopened product admits the live compaction and its
``resume()`` drives it: the pinned request is resent exactly once after a
cut before the classifying commit and never after it; the summary is placed
and its spend counted once, and no generation request is sent.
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
from typing import Any

import pytest
from compaction_task_support import MANUAL, Both, text
from sqlite_child_support import PRELUDE
from test_compaction_task_sigkill import CHILD as TASK_CHILD
from test_inbox_boundaries import Script, state
from test_product_session import profile

from pipy_harness import durable_product_api as api
from pipy_harness.native.durable.agent_settings import HarnessSettings
from pipy_harness.native.durable.completed_values import document
from pipy_harness.native.durable.generation import USAGE_DOC
from pipy_harness.native.durable.inspection_read import tasks

KEYS = ("HOME", "XDG_STATE_HOME", "PIPY_CONFIG_HOME", "PIPY_AUTH_DIR")
SETTINGS = HarnessSettings(compaction=MANUAL)

# The DE29b child's kill hooks, driving a product ``compact()`` instead of
# a plain scheduler.
CHILD = (
    TASK_CHILD.split("if cut != ", 1)[0]
    + r"""
import asyncio
from compaction_task_support import MANUAL, Both
from test_inbox_boundaries import Script
from test_product_session import profile
from pipy_harness import durable_product_api as api
from pipy_harness.native.durable.agent_settings import HarnessSettings

if cut != "request":
    setattr(sqlite, "_" + cut + "_commit", barrier)
wire = Both(
    Script(),
    Summarizer(effects=root / "effects", on_request=die if cut == "request" else None),
)

async def main():
    product = await api.open_durable_product_session(
        root / "cuts.sqlite",
        workspace=root,
        profile=profile(root, wire),
        tools={},
        settings=HarnessSettings(compaction=MANUAL),
    )
    await product.compact()

asyncio.run(main())
raise AssertionError("missing cut")
"""
)


async def prepared(path: Path) -> tuple[int, int]:
    wire = Both(Script())
    async with await api.create_durable_product_session(
        path,
        workspace=path.parent,
        profile=profile(path.parent, wire),
        tools={},
        settings=SETTINGS,
    ) as p:
        for label in ("1", "2", "3"):
            await p.submit(text(f"u{label}", 100))
            await p.resume()
        storage = p._session._owner.storage
        cid = p._conversation_id
        usage = await p._read(lambda: document(storage, USAGE_DOC, cid))
        assert usage is not None
        return cid, usage["models"]["openai/gpt-test"]["output"]


@pytest.mark.parametrize("cut", ["request", "before", "after"])
def test_one_resend_per_cut_and_none_after_the_classifying_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cut: str
) -> None:
    for name in KEYS:
        monkeypatch.setenv(name, str(tmp_path / name))
    path = tmp_path / "cuts.sqlite"
    cid, spent = asyncio.run(asyncio.wait_for(prepared(path), 30))

    child = subprocess.run(
        [sys.executable, "-I", "-c", PRELUDE + CHILD, str(tmp_path), cut],
        capture_output=True,
        timeout=60,
        env={key: os.environ[key] for key in KEYS},
    )
    assert child.returncode == -signal.SIGKILL, child.stderr.decode()
    effects = (tmp_path / "effects").read_text().splitlines()
    assert [json.loads(line) for line in effects] == ["request"]
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)

    async def reopened() -> None:
        wire = Both(Script())
        async with await api.open_durable_product_session(
            path,
            workspace=tmp_path,
            profile=profile(tmp_path, wire),
            tools={},
            settings=SETTINGS,
        ) as p:
            storage = p._session._owner.storage

            def rows() -> list[dict[str, Any]]:
                found = tasks(storage, cid)
                return [row for row in found if row["kind"] == "pi.compaction"]

            [row] = await p._read(rows)
            committed = cut == "after"
            assert (row["state"]["status"] == "terminal") is committed
            result = await p.resume()
            assert result.status == "terminal"
            [row] = await p._read(rows)
            assert row["state"]["outcome"]["status"] == "completed"
            # Exactly one resend per cut before the classifying commit.
            assert len(wire.summarizer.calls) == (0 if committed else 1)
            seen = await state(p)
            kinds = [kind for _, kind, _ in seen["trace"]]
            assert kinds.count("pi.compaction") == 1
            assert seen["live"] == {}
            usage = await p._read(lambda: document(storage, USAGE_DOC, cid))
            assert usage is not None
            # The summarizer's spend, counted once.
            assert usage["models"]["openai/gpt-test"]["output"] == spent + 10
            assert wire.run.bodies == []

    asyncio.run(asyncio.wait_for(reopened(), 30))
