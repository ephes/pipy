"""DE29i: one internal write admission for summaries and resets.

``admit_summary`` (DE29b/c) and ``admit_reset`` (DE30d) admit their write
drafts through ``write_admission.admit_write`` (Pi ``admitSubmission``):
busy or idle with queued items, queued (and, idle with a product binding,
placed by a final boundary in the same commit); idle with an empty inbox,
placed at once. Only a summary checks its head against the newest placed
head and settles ``unanswered``/``stale`` (a reset's head is itself).

Memory and SQLite, the SQLite leg read again from the reopened file. The
busy, queued and boundary paths keep their own tests
(``test_compaction_busy.py``, ``test_conversation_reset.py``,
``test_reset_races.py``); here the shared function is pinned as the one
path both take, with the head check only on the summary's side.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from compaction_task_support import conversation

from pipy_harness.native.durable import write_admission
from pipy_harness.native.durable.compaction import summary_entry
from pipy_harness.native.durable.compaction_placement import admit_summary
from pipy_harness.native.durable.conversation_reset import admit_reset, reset
from pipy_harness.native.durable.inbox import DEFAULT_QUEUE_MODES
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.records import SubmissionRecord
from pipy_harness.native.durable.session_core import AsyncTx, Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import EntryQuery


class Rig:
    def __init__(self, kind: str, path: Path) -> None:
        self.kind, self.path = kind, path
        store = (
            MemoryStorage()
            if kind == "memory"
            else open_sqlite_storage(str(path), mode="create")
        )
        self.session = Session(store)

    def reopened(self) -> Session:
        """The SQLite file read again; the Memory store as it is."""
        if self.kind == "memory":
            return self.session
        self.session.close(timeout=10)
        self.session = Session(open_sqlite_storage(str(self.path), mode="open"))
        return self.session


@pytest.fixture(params=["memory", "sqlite"])
def rig(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[Rig]:
    made = Rig(request.param, tmp_path / "session.sqlite")
    yield made
    made.session.close(timeout=10)


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Every call of the shared admission, with its head-check flag."""

    seen: list[dict[str, Any]] = []
    shared = write_admission.admit_write

    async def spy(*args: Any, **kwargs: Any) -> Any:
        seen.append({"kind": args[2]["kind"], "stale": kwargs["check_head"]})
        return await shared(*args, **kwargs)

    monkeypatch.setattr(write_admission, "admit_write", spy)
    return seen


def stored(session: Session, cid: int) -> list[dict[str, Any]]:
    page = session.commit(
        lambda tx: tx.scan_entries(
            EntryQuery({"conversationId": cid, "order": "ascending"}), 100
        )
    )
    return [record.to_tree() for record in page.items]


def kinds(session: Session, cid: int) -> list[str]:
    return [entry["kind"] for entry in stored(session, cid)]


def summary(session: Session, cid: int, task_id: int, head: int) -> int:
    async def admit(tx: AsyncTx) -> int:
        return await admit_summary(
            tx, cid, task_id, summary_entry(head, "S", "manual"), DEFAULT_QUEUE_MODES
        )

    async def commit() -> int:
        return await session.acommit(admit)

    return asyncio.run(commit())


def submission(session: Session, sid: int) -> dict[str, Any]:
    found = session.commit(lambda tx: tx.submission(sid))
    assert found is not None
    tree: dict[str, Any] = found.to_tree()
    return tree


def test_summary_and_reset_take_the_one_shared_admission(
    rig: Rig, calls: list[dict[str, Any]]
) -> None:
    session = rig.session
    cid = conversation(session, "1", "2")
    kept = stored(session, cid)[2]["id"]  # u2
    sid = summary(session, cid, 7, kept)
    reset_row = reset(session, cid, "handoff", request_id="r")
    assert calls == [
        {"kind": "pi.compaction", "stale": True},
        {"kind": "pi.reset", "stale": False},
    ]
    session = rig.reopened()
    placed = submission(session, sid)
    assert placed["status"] == "done" and placed["requestId"] == "compaction:7"
    assert reset_row.to_tree()["status"] == "done"
    assert kinds(session, cid) == [
        "pi.user",
        "pi.assistant",
        "pi.user",
        "pi.assistant",
        "pi.compaction",
        "pi.reset",
    ]
    # A known request ID returns its submission without a second admission.
    assert summary(session, cid, 7, kept) == sid
    again = reset(session, cid, "handoff", request_id="r")
    assert again.id == reset_row.id
    assert len(calls) == 2


def test_only_a_summary_settles_stale_behind_a_newer_head(
    rig: Rig, calls: list[dict[str, Any]]
) -> None:
    session = rig.session
    cid = conversation(session, "1", "2")
    first, _, kept = (entry["id"] for entry in stored(session, cid)[:3])
    summary(session, cid, 1, kept)  # the head marker on u2
    stale = summary(session, cid, 2, first)  # an older head

    async def admit(tx: AsyncTx) -> SubmissionRecord:
        return await admit_reset(tx, cid)

    async def commit() -> SubmissionRecord:
        return await session.acommit(admit)

    done = asyncio.run(commit())
    session = rig.reopened()
    row = submission(session, stale)
    assert (row["status"], row["reason"]) == ("unanswered", "stale")
    assert done.to_tree()["status"] == "done"
    assert kinds(session, cid)[-2:] == ["pi.compaction", "pi.reset"]
    assert [call["stale"] for call in calls] == [True, True, False]
