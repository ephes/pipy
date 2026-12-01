"""Compare ordinary completion and a later child-only write with the Pi SQLite trace."""

import asyncio
import json
from contextlib import closing
from pathlib import Path

from owned_completing_support import DONE, definition

from pipy_harness.native.durable.inspection import inspect_live
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage

FIXTURE = (
    Path(__file__).parents[1]
    / "fixtures/durable/owned-conversation-reopen.expected.json"
)


def test_child_accepts_a_private_entry_after_its_ordinary_owner_completes(tmp_path):
    pi = json.loads(FIXTURE.read_text())
    path = str(tmp_path / "owned.sqlite")

    async def finish(task, runtime, context):
        await runtime.commit(lambda tx, row: DONE)

    work = definition("test.finish", finish)
    with closing(Session(open_sqlite_storage(path, mode="create"))) as session:
        root = session.commit(
            lambda tx: tx.create_conversation({"kind": "ownerless"})
        ).id

        def family(tx):
            owner = tx.create_task(
                work, None, ownership={"kind": "conversation"}, conversation_id=root
            )
            ownership = {"kind": "task", "taskId": owner}
            member = tx.create_task(work, None, ownership=ownership)
            child = tx.create_conversation(ownership)
            return owner, member, child.id

        owner, member, child = session.commit(family)
        scheduler = TaskScheduler(session, [work])
        scheduler.open()
        pending = inspect_live(session).tasks
        assert [node.task_id for node in pending] == [owner, member]
        assert [node.owner_id for node in pending] == [None, owner]
        assert [
            {
                "status": node.status,
                "inRoot": node.conversation_id == root,
                "owner": None if node.owner_id is None else "owner",
            }
            for node in pending
        ] == pi["pending"]

        async def outcomes():
            async with asyncio.timeout(10):
                return await asyncio.gather(
                    scheduler.await_task(owner), scheduler.await_task(member)
                )

        assert [
            task.to_tree()["state"]["outcome"]["status"]
            for task in asyncio.run(outcomes())
        ] == pi["outcomes"]
        assert [node.task_id for node in inspect_live(session).tasks] == pi["after"]

    with closing(Session(open_sqlite_storage(path, mode="open"))) as reopened:
        assert inspect_live(reopened).tasks == ()
        entry = reopened.commit(
            lambda tx: tx.append_entry(
                child, {"kind": "after-owner", "data": {"n": 17}}
            )
        )

    with closing(open_sqlite_storage(path, mode="open")) as store:
        assert store.conversation(child).to_tree()["owner"] == {
            "conversationId": root,
            "taskId": owner,
        }
        lookup = store.entry(entry.id, conversation_id=child)
        assert lookup is not None
        row = lookup.entry.to_tree()
        assert {k: row[k] for k in ("kind", "data")} == pi["entry"]
        assert (store.entry(entry.id, conversation_id=root) is not None) == pi[
            "visibleInRoot"
        ]
