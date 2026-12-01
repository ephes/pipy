"""SQLite recovery at the DE16e boundary, before handler dispatch."""

from contextlib import closing

from ordinary_abort_support import mark
from owned_completing_support import make_child
from restart_policy_live_support import owner
from task_migration_support import Rig, definition, sqlite_rows

from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage


def test_repeated_paused_open_preserves_only_the_foreground_marks(tmp_path):
    with closing(Rig("sqlite", tmp_path)) as rig:
        task = definition("reopen.work")
        parent = rig.create(task)
        child = make_child(rig, parent, task)
        conversation = rig.session.commit(
            lambda tx: tx.create_conversation({"kind": "task", "taskId": child})
        ).id

        def create_member(background):
            return rig.session.commit(
                lambda tx: tx.create_task(
                    task,
                    None,
                    conversation_id=conversation,
                    ownership={"kind": "conversation"},
                    background=background,
                )
            )

        leaf = create_member(False)
        background = create_member(True)
        excluded = make_child(rig, background, task)
        unrelated = rig.create(task)
        scheduler = owner(rig, [task])
        rig.change(leaf, lambda row: row.update(restarts=2, memos={"receipt": 7}))
        expected = {
            key: rig.record(key)
            for key in (parent, child, leaf, background, excluded, unrelated)
        }
        for key in (parent, child, leaf):
            expected[key]["abortRequested"] = True
        del expected[leaf]["restarts"]
        assert mark(scheduler, parent) == "marked"
        before_close = sqlite_rows(rig.path)

    for _ in range(2):
        storage = open_sqlite_storage(str(rig.path), mode="open")
        with closing(Session(storage)) as session:
            TaskScheduler(session, [task]).open()
            observed = session.read_on_line(
                lambda: {key: storage.task(key).to_tree() for key in expected}
            )
            assert observed == expected
        assert sqlite_rows(rig.path) == before_close
