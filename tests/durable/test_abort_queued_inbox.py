"""DE16/P10 replay of Pi's queued-input and passive-write abort cases (DE19a inbox).

Pi durable 1.5.0 (`f9a26365`), `harness-ownership.test.ts` lines 609, 656
and 695: an owner abort withdraws queued inputs in its owned conversations but
keeps its own conversation's queue; a conversation abort withdraws that
conversation's queued inputs; both keep queued writes. Pi marks a conversation
busy through `pi.live.run`. Native is busy while a generation is live, so live
generations stand in for both runs here.

Native preserves writes, passive entries and the owner's own queue, and
withdraws the queued inputs in scope (DE19d), as Pi does: a conversation
abort in its mark's commit, a task abort in the reconcile pass below the
cancelled owner.
"""

import asyncio
import json
import threading
import time
from dataclasses import replace
from types import SimpleNamespace

import pytest
from ordinary_abort_support import ABORTED
from ordinary_owned_live_support import reopen
from ordinary_waiting_support import waiting
from owned_completing_support import States
from restart_policy_live_support import owner
from task_migration_support import Rig, definition
from tool_support import definitions

from pipy_harness.native.agent.content import ProductContent
from pipy_harness.native.agent.messages import AgentUserMessage
from pipy_harness.native.durable import inbox
from pipy_harness.native.durable.canonical_codec import encode_canonical
from pipy_harness.native.durable.generation import message_entry
from pipy_harness.native.durable.inspection_read import peek_document
from pipy_harness.native.durable.storage import EntryQuery, SubmissionQuery

# Pi's observed settlement of a queued input below the aborted owner.
PI_WITHDRAWN = {"status": "unanswered", "reason": "aborted"}


@pytest.fixture(params=["memory", "sqlite"])
def rig(request, tmp_path):
    value = Rig(request.param, tmp_path)
    try:
        yield value
    finally:
        value.close()


def _generation(rig, conv, generation, snapshot):
    rig.session.commit(
        lambda tx: tx.append_entry(
            conv, message_entry(AgentUserMessage(ProductContent("input")))
        )
    )
    return rig.session.commit(
        lambda tx: tx.create_task(
            generation,
            encode_canonical(snapshot),
            ownership={"kind": "conversation"},
            conversation_id=conv,
        )
    )


def _admit(rig, conv, mode, payload):
    return rig.session.commit(lambda tx: inbox.admit(tx, conv, mode, payload).id)


def _observe(rig, conversations):
    def read():
        storage = rig.storage
        observed = {}
        for conv in conversations:
            saved = peek_document(storage, inbox.INBOX, conv)
            rows = storage.scan_submissions(
                SubmissionQuery({"conversationId": conv}), 100
            ).items
            entries = storage.scan_entries(EntryQuery({"conversationId": conv}), 100)
            observed[conv] = {
                "inbox": [] if saved is None else saved["value"]["items"],
                "submissions": {r.id: r.to_tree() for r in rows},
                "entries": {e.id: e.to_tree() for e in entries.items},
            }
        return observed

    return rig.session.read_on_line(read)


# Pi's queued inputs withdrawn by each scope; every write stays queued.
PI_WITHDRAWS = {"task": {"below_input"}, "conversation": {"own_input", "below_input"}}


def _assert_preserved(observed, before, queued, withdrawn):
    rows = {k: v for conv in observed.values() for k, v in conv["submissions"].items()}
    passive = queued["below_passive"]
    (below,) = (c for c, v in before.items() if passive in v["submissions"])
    entry = before[below]["submissions"][passive]["entry"]
    # Pi-equal: writes, passive entries and inbox items survive.
    for name in queued.keys() - withdrawn - {"below_passive"}:
        assert rows[queued[name]]["status"] == "queued", name
    assert rows[passive] == before[below]["submissions"][passive]
    # The passive write's own entry is unchanged, as are all others.
    assert observed[below]["entries"][entry]["kind"] == "note"
    assert observed[below]["entries"][entry]["data"] == 1
    for conv in before:
        assert observed[conv]["entries"] == before[conv]["entries"]
    # Pi settles these inputs unanswered/aborted and removes their items.
    gone = {queued[name] for name in withdrawn}
    for name in withdrawn:
        row = rows[queued[name]]
        assert {k: row.get(k) for k in PI_WITHDRAWN} == PI_WITHDRAWN, name
        assert "detail" not in row
    for conv in before:
        assert observed[conv]["inbox"] == [
            item for item in before[conv]["inbox"] if item["id"] not in gone
        ]


def _jsonable(observed):
    return {
        str(conv): {
            **value,
            "submissions": {str(k): v for k, v in value["submissions"].items()},
            "entries": {str(k): v for k, v in value["entries"].items()},
        }
        for conv, value in observed.items()
    }


def _scenario(rig, tmp_path):
    """An owner waiting on a live generation, an owned conversation and queues."""
    generation, tool, snapshot = definitions(tmp_path)
    entered = threading.Event()

    async def hold(_row, _runtime, ctx):
        entered.set()
        await ctx.signal.wait()

    generation = replace(generation, phases={**generation.phases, "prepare": hold})

    async def abort(_row, runtime, _context):
        await runtime.commit(lambda _tx, _row: ABORTED)

    task = replace(definition("inbox.owner"), abort=abort)
    parent = rig.create(task)
    own = rig.conversation
    first = _generation(rig, own, generation, snapshot)
    rig.change(parent, lambda row: row.update(state=waiting(first)))
    below = rig.session.commit(
        lambda tx: tx.create_conversation({"kind": "task", "taskId": parent})
    ).id
    scheduler = owner(rig, [task, generation, tool])
    states = States(rig)
    scheduler.resume()
    assert entered.wait(5)

    # As in the DE16j built-in case, adopt the live root generation; the
    # owner keeps waiting on it. A pending generation keeps the owned
    # conversation busy; the held slot keeps it from starting.
    def adopt(tx):
        model = tx.task(first).to_tree()
        tx.set_task({**model, "owner": parent})

    rig.session.commit(adopt)
    second = _generation(rig, below, generation, snapshot)
    queued = {
        "own_input": _admit(rig, own, "followUp", "own"),
        "own_write": _admit(rig, own, "write", {"kind": "note", "model": []}),
        "below_input": _admit(rig, below, "steer", "below"),
        "below_write": _admit(rig, below, "write", {"kind": "note", "model": []}),
        "below_passive": _admit(rig, below, "write", {"kind": "note", "data": 1}),
    }
    before = _observe(rig, (own, below))
    assert [i["id"] for i in before[own]["inbox"]] == [
        queued["own_input"],
        queued["own_write"],
    ]
    assert [i["id"] for i in before[below]["inbox"]] == [
        queued["below_input"],
        queued["below_write"],
    ]
    rows = {**before[own]["submissions"], **before[below]["submissions"]}
    assert rows[queued["below_passive"]]["status"] == "done"
    assert all(
        rows[sid]["status"] == "queued"
        for name, sid in queued.items()
        if name != "below_passive"
    )
    return SimpleNamespace(
        scheduler=scheduler,
        states=states,
        parent=parent,
        own=own,
        below=below,
        first=first,
        second=second,
        queued=queued,
        before=before,
        definitions=[task, generation, tool],
    )


@pytest.mark.parametrize("scope", ["task", "conversation"])
def test_abort_keeps_queued_writes_and_withdraws_queued_inputs(rig, tmp_path, scope):
    scenario = _scenario(rig, tmp_path)
    scheduler, states, parent = scenario.scheduler, scenario.states, scenario.parent
    own, below, queued = scenario.own, scenario.below, scenario.queued
    first, second, before = scenario.first, scenario.second, scenario.before
    if scope == "task":
        assert asyncio.run(scheduler.aabort_task(parent)) == "marked"
    else:
        # Returns once the conversation's foreground work is idle.
        asyncio.run(asyncio.wait_for(scheduler.aabort_conversation(own), 10))
    assert states.wait(parent, "terminal")["state"] == ABORTED
    for model in (first, second):
        assert states.wait(model, "terminal")["state"]["outcome"]["status"] == (
            "aborted"
        )
    asyncio.run(scheduler.apause())
    after = _observe(rig, (own, below))
    observations = [after]
    if rig.backend == "sqlite":
        for _ in range(2):
            reopen(rig)
            observations.append(_observe(rig, (own, below)))
        assert observations[1] == observations[2]

    withdrawn = PI_WITHDRAWS[scope]
    for observed in observations:
        _assert_preserved(observed, before, queued, withdrawn)

    (tmp_path / "native-abort-queued-inbox.json").write_text(
        json.dumps(
            {
                "backend": rig.backend,
                "scope": scope,
                "queued": queued,
                "before": _jsonable(before),
                "after": [_jsonable(observed) for observed in observations],
                "pi_withdrawn": sorted(withdrawn),
                "pi_settlement": PI_WITHDRAWN,
                "owner": "DE19d",
            },
            indent=2,
        )
    )


def _reopen_committed(rig):
    """A fresh Session over the last committed image (Memory) or file (SQLite)."""
    from task_migration_support import ObservedStorage

    from pipy_harness.native.durable.memory import MemoryStorage
    from pipy_harness.native.durable.session_core import Session
    from pipy_harness.native.durable.sqlite import open_sqlite_storage

    previous = rig.storage
    try:
        rig.session.close(timeout=5)
    except Exception:  # noqa: BLE001 - the cut failed the Session
        pass
    rig.scheduler = None
    if rig.backend == "sqlite":
        inner = open_sqlite_storage(str(rig.path), mode="open")
    else:
        inner = MemoryStorage()
        with previous.inner._lock:
            inner._state = previous.inner._state.detached()
    rig.storage = ObservedStorage(inner)
    rig.session = Session(rig.storage)


def _withdrawal_cut(target, fired):
    """Fail the first commit that settles ``target`` unanswered."""

    def stop(writes):
        if fired.is_set():
            return
        for write in writes:
            value = write.to_tree()
            if (
                value["type"] == "submission"
                and value["value"]["id"] == target
                and value["value"]["status"] == "unanswered"
            ):
                fired.set()
                raise RuntimeError("cut withdrawal")

    return stop


def _finish_abort(rig, scenario, scope):
    """Pi repeats a conversation abort; a task abort's durable mark makes the
    reopened scheduler's reconcile repair the withdrawal."""
    scheduler = owner(rig, scenario.definitions)
    scheduler.resume()
    if scope == "conversation":
        asyncio.run(asyncio.wait_for(scheduler.aabort_conversation(scenario.own), 10))
    deadline = time.monotonic() + 10
    while rig.record(scenario.parent)["state"]["status"] != "terminal":
        assert time.monotonic() < deadline
        time.sleep(0.01)
    asyncio.run(scheduler.apause())


@pytest.mark.parametrize("cut", ["before", "after"])
@pytest.mark.parametrize("scope", ["task", "conversation"])
def test_withdrawal_commits_with_its_abort(rig, tmp_path, scope, cut):
    """Cut the commit that withdraws: the mark's (conversation abort) or the
    cascade reconcile's (task abort). Reopen, then finish the abort."""
    scenario = _scenario(rig, tmp_path)
    target = scenario.queued["below_input"]
    fired = threading.Event()
    rig.storage.cut_writes(cut, _withdrawal_cut(target, fired))
    try:
        if scope == "task":
            asyncio.run(scenario.scheduler.aabort_task(scenario.parent))
        else:
            asyncio.run(
                asyncio.wait_for(
                    scenario.scheduler.aabort_conversation(scenario.own), 10
                )
            )
    except Exception:  # noqa: BLE001 - the cut fails the Session
        pass
    assert fired.wait(5)
    _reopen_committed(rig)
    conversations = (scenario.own, scenario.below)
    observed = _observe(rig, conversations)
    rows = {k: v for c in observed.values() for k, v in c["submissions"].items()}
    tasks = {
        t: rig.record(t)["abortRequested"]
        for t in (scenario.parent, scenario.first, scenario.second)
    }
    withdrawn = PI_WITHDRAWS[scope]
    for name in withdrawn:
        row = rows[scenario.queued[name]]
        if cut == "before":
            assert row["status"] == "queued", name
        else:
            assert {k: row.get(k) for k in PI_WITHDRAWN} == PI_WITHDRAWN, name
    if scope == "conversation":
        # The marks and the withdrawal publish together or not at all.
        assert set(tasks.values()) == {cut == "after"}
    else:
        assert tasks[scenario.parent] is True
    if cut == "before":
        _finish_abort(rig, scenario, scope)
        observed = _observe(rig, conversations)
    _assert_preserved(observed, scenario.before, scenario.queued, withdrawn)


def test_abort_of_an_idle_scope_creates_no_document(rig, tmp_path):
    """Withdrawal reads a missing inbox without staging one."""
    generation, tool, snapshot = definitions(tmp_path)
    task = replace(definition("inbox.owner"))
    scheduler = owner(rig, [task, generation, tool])
    scheduler.resume()
    commits = len(rig.storage.commits)
    asyncio.run(asyncio.wait_for(scheduler.aabort_conversation(rig.conversation), 10))
    asyncio.run(scheduler.apause())
    written = [
        write.to_tree()["type"]
        for writes in rig.storage.commits[commits:]
        for write in writes
    ]
    assert "document" not in written
    assert peek_document(rig.storage, inbox.INBOX, rig.conversation) is None
