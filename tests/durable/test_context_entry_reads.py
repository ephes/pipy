"""DE20d: raw-history entry reads for tasks (Pi 1.5 bridge U48).

Ports Pi ``test/harness-hook-reads.test.ts`` "pages a task's conversation
history by entry ID range" (pin ``f9a26365``). ``TaskRuntime.entries`` pages
the raw entries of the task's conversation, which compaction never changes:
head markers and edits shape only the derived context. Runs over Memory,
SQLite and a reopened SQLite store.
"""

from __future__ import annotations

import asyncio
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from owned_completing_support import DONE, definition

from pipy_harness.native.agent import (
    AgentAssistantMessage,
    AgentUserMessage,
    ProductContent,
)
from pipy_harness.native.durable.canonical_codec import encode_canonical
from pipy_harness.native.durable.context import read_session_context
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage


def _model(message: object) -> list[object]:
    return [encode_canonical(message)]


def _reader(pages: list[Any], errors: list[str]) -> Any:
    async def run(task: Any, runtime: Any, context: Any) -> None:
        first = await runtime.entries({"order": "ascending"}, 1)
        pages.append([entry.id for entry in first.items])
        rest = await runtime.entries({"order": "ascending"}, 1, first.next)
        pages.append([entry.id for entry in rest.items])
        bounded = await runtime.entries(
            {"minEntryId": rest.items[0].id, "maxEntryId": rest.items[0].id}, 10
        )
        pages.append([entry.id for entry in bounded.items])
        whole = await runtime.entries(None, 100)
        pages.append([entry.id for entry in whole.items])
        assert whole.next is None
        # Any positive safe integer is a page size, as Storage takes it.
        largest = await runtime.entries(None, 2**53 - 1)
        assert [e.id for e in largest.items] == pages[-1]
        for bad, limit, cursor in (
            ({"conversationId": 1}, 1, None),
            (["order"], 1, None),
            (None, 0, None),
            (None, True, None),
            (None, 2**53, None),
            (None, 1, "next"),
        ):
            try:
                await runtime.entries(bad, limit, cursor)
            except (TypeError, ValueError) as error:
                errors.append(type(error).__name__)
        # The refused reads never reached Storage; the Session still reads.
        again = await runtime.entries({"order": "ascending"}, 1)
        assert [e.id for e in again.items] == pages[0]
        await runtime.commit(lambda tx, row: DONE)

    return definition("test.reader", run)


class Reader:
    """One scheduler per Session; each read runs a fresh reader task."""

    def __init__(self, session: Session) -> None:
        self.session = session
        self.pages: list[Any] = []
        self.errors: list[str] = []
        self.task = _reader(self.pages, self.errors)
        self.scheduler = TaskScheduler(session, [self.task])
        self.scheduler.open()

    def read(self, conversation: int) -> tuple[list[Any], list[str]]:
        self.pages.clear()
        self.errors.clear()
        task_id = self.session.commit(
            lambda tx: tx.create_task(
                self.task,
                None,
                ownership={"kind": "conversation"},
                conversation_id=conversation,
            )
        )

        async def wait() -> Any:
            async with asyncio.timeout(10):
                return await self.scheduler.await_task(task_id)

        record = asyncio.run(wait()).to_tree()
        assert record["state"]["outcome"]["status"] == "completed", record
        return list(self.pages), list(self.errors)


@pytest.mark.parametrize("kind", ["memory", "sqlite"])
def test_a_task_pages_raw_history_unchanged_by_compaction(
    kind: str, tmp_path: Path
) -> None:
    path = str(tmp_path / "reads.sqlite")
    store = (
        MemoryStorage()
        if kind == "memory"
        else open_sqlite_storage(path, mode="create")
    )
    with closing(Session(store)) as session:
        cid = session.commit(
            lambda tx: tx.create_conversation({"kind": "ownerless"})
        ).id

        def append(draft: dict[str, Any]) -> int:
            return session.commit(lambda tx: tx.append_entry(cid, draft)).id

        first = append(
            {"kind": "pi.user", "model": _model(AgentUserMessage(ProductContent("go")))}
        )
        answer = append(
            {
                "kind": "pi.assistant",
                "model": _model(AgentAssistantMessage(ProductContent("done"))),
            }
        )
        reader = Reader(session)
        pages, errors = reader.read(cid)
        assert pages == [[first], [answer], [answer], [answer, first]]
        assert errors == [
            "TypeError",
            "TypeError",
            "ValueError",
            "ValueError",
            "ValueError",
            "TypeError",
        ]

        # A compaction summary and a reset change the context, not the history.
        summary = append(
            {
                "kind": "summary",
                "head": answer,
                "model": _model(AgentUserMessage(ProductContent("summary"))),
            }
        )
        reset = append({"kind": "reset", "head": "self"})
        view = read_session_context(session, cid)
        assert [e.id for e in view.entries] == [reset]
        pages, _ = reader.read(cid)
        assert pages == [[first], [answer], [answer], [reset, summary, answer, first]]
    if kind == "sqlite":
        with closing(Session(open_sqlite_storage(path, mode="open"))) as reopened:
            again, _ = Reader(reopened).read(cid)
        assert again == pages
    if kind == "memory":
        store.close()
