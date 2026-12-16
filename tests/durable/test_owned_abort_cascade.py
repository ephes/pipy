"""DE16j foreground cascade, durable child receipts, and SQLite mark boundaries."""

import asyncio
import json
import signal
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest
from ordinary_abort_active_core_support import Gate
from ordinary_abort_support import ABORTED, mark
from ordinary_owned_live_support import reopen
from ordinary_waiting_support import waiting
from owned_completing_support import DONE, States, make_child
from restart_policy_live_support import Tickets, owner
from sqlite_child_support import Child
from task_migration_support import ObservedStorage, Rig, definition, sqlite_rows
from tool_support import definitions

from pipy_harness.native.agent.content import ProductContent
from pipy_harness.native.agent.messages import AgentUserMessage
from pipy_harness.native.durable.canonical_codec import (
    decode_canonical,
    encode_canonical,
)
from pipy_harness.native.durable.generation import message_entry
from pipy_harness.native.durable.scheduler import InvocationEnded
from pipy_harness.native.durable.session_core import CommitCallback, Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import Storage, StorageWrite

FAILED = {"status": "failed", "error": {"message": "saved failure"}}


@pytest.fixture(params=["memory", "sqlite"])
def rig(request, tmp_path):
    value = Rig(request.param, tmp_path)
    try:
        yield value
    finally:
        value.close()


def conversation(rig, parent):
    return rig.session.commit(
        lambda tx: tx.create_conversation({"kind": "task", "taskId": parent})
    ).id


def in_conversation(rig, conv, task, value=None, *, background=False):
    return rig.session.commit(
        lambda tx: tx.create_task(
            task,
            value,
            ownership={"kind": "conversation"},
            conversation_id=conv,
            background=background,
        )
    )


def publication_batch(commit):
    return [
        change.to_tree()
        if isinstance(change, StorageWrite)
        else {"type": "document." + change.kind, "value": change.record.to_tree()}
        for change in commit.changes
    ]


def trace(rig):
    batches = []
    rig.session.observe_commits(
        CommitCallback(
            lambda publication: batches.append(publication_batch(publication))
        )
    )
    return batches


def task_rows(batch):
    return {w["value"]["id"]: w["value"] for w in batch if w["type"] == "task"}


def test_cleanup_reads_terminal_child_receipts_across_both_edges(rig, tmp_path):
    children, entries = {}, []

    async def abort(row, runtime, _context):
        receipts = [
            (await asyncio.to_thread(rig.record, child))["state"]
            for child in children[row["id"]]
        ]
        entries.append((row["id"], receipts, row["state"]["checkpoint"]))
        await runtime.commit(lambda _tx, _row: ABORTED)

    task = replace(definition("cascade.work"), abort=abort)
    absent = definition("independent.work")
    parent = rig.create(task)
    child = make_child(rig, parent, task)
    conv = conversation(rig, child)
    leaf = in_conversation(rig, conv, task)
    background = in_conversation(rig, conv, absent, background=True)
    bg_child = make_child(rig, background, absent)
    foreign = rig.create(absent)
    untouched = {id: rig.record(id) for id in (background, bg_child, foreign)}
    rig.change(parent, lambda r: r.update(state=waiting(foreign)))
    rig.change(child, lambda r: r.update(state=waiting(foreign)))
    children.update({parent: [child], child: [leaf], leaf: []})
    batches = trace(rig)
    scheduler = owner(rig, [task])
    states = States(rig)
    assert mark(scheduler, parent) == "marked"
    scheduler.resume()
    assert states.wait(parent, "terminal")["state"] == ABORTED
    asyncio.run(scheduler.apause())
    assert entries == [
        (leaf, [], task.initial(None)),
        (child, [ABORTED], waiting(foreign)["checkpoint"]),
        (parent, [ABORTED], waiting(foreign)["checkpoint"]),
    ]
    assert {id: rig.record(id) for id in untouched} == untouched
    (tmp_path / "native-cascade.json").write_text(
        json.dumps(dict(entries=entries, batches=batches))
    )


MARK_PROCESS = """
import asyncio, threading
from pipy_harness.native.durable import sqlite
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from task_migration_support import definition
path, target, cut = sys.argv[1:]
session = Session(sqlite.open_sqlite_storage(path, mode="open"))
scheduler = TaskScheduler(session, [definition("cut.work")])
scheduler.open()
def boundary(connection):
    say("mark", in_transaction=connection.in_transaction)
    assert threading.Event().wait(30)
setattr(sqlite, "_" + cut + "_commit", boundary)
asyncio.run(scheduler.aabort_leaf(int(target)))
"""


def mark_cut_task(calls):
    """The registered work of the mark cut; ``calls`` records each dispatch."""

    async def abort(row, runtime, _ctx):
        calls.append(("abort", row["id"]))
        await runtime.commit(lambda _tx, _row: ABORTED)

    async def phase(row, runtime, _ctx):
        calls.append(("run", row["id"]))
        await runtime.commit(lambda _tx, _row: DONE)

    return replace(definition("cut.work", phase=phase), abort=abort)


def kill_at_mark(rig, tmp_path, cut):
    """Seed parent, child, leaf and an unregistered task, then SIGKILL a
    fresh owner around the parent's abort mark COMMIT."""
    task = mark_cut_task([])
    parent = rig.create(task)
    child = make_child(rig, parent, task)
    leaf = in_conversation(rig, conversation(rig, child), task)
    other = rig.create(definition("unregistered"))
    ids = (parent, child, leaf, other)
    original = {id: rig.record(id) for id in ids}
    before = sqlite_rows(rig.path)
    rig.close()
    with Child(MARK_PROCESS, str(rig.path), str(parent), cut, home=tmp_path) as process:
        assert process.expect("mark")["in_transaction"] is (cut == "before")
        process.kill_group()
        assert process.wait() == -signal.SIGKILL
        process.wait_stdout_eof()
        evidence = process.evidence()
    return ids, original, before, evidence


def rig_at(path):
    """A Rig on an existing SQLite store, for a fresh recovery process."""
    rig = Rig.__new__(Rig)
    rig.backend, rig.path, rig.scheduler = "sqlite", Path(path), None
    rig.storage = ObservedStorage(open_sqlite_storage(str(path), mode="open"))
    rig.session = Session(rig.storage)
    return rig


def recover_mark_cut(rig, ids, original, before, cut):
    """The reopened rows carry the mark only after its COMMIT, nothing runs
    at open, and one resume drains leaf, child and parent once each."""
    parent, _child, leaf, other = ids
    calls = []
    task = mark_cut_task(calls)
    expected = {
        id: {**row, "abortRequested": cut == "after" and id != other}
        for id, row in original.items()
    }
    assert {id: rig.record(id) for id in original} == expected
    if cut == "before":
        assert sqlite_rows(rig.path) == before
    batches = trace(rig)
    scheduler = owner(rig, [task])
    assert calls == [] and batches == []
    if cut == "after":
        states = States(rig)
        scheduler.resume()
        assert states.wait(parent, "terminal")["state"] == ABORTED
        asyncio.run(scheduler.apause())
        assert calls == [("abort", id) for id in (leaf, _child, parent)]
        assert rig.record(other) == original[other]
        stable = sqlite_rows(rig.path)
        reopen(rig)
        owner(rig, [task])
        assert sqlite_rows(rig.path) == stable
    return {"ids": ids, "calls": calls, "batches": batches, "reopened": expected}


@pytest.mark.parametrize("cut", ["before", "after"])
@pytest.mark.parametrize("rig", ["sqlite"], indirect=True)
def test_atomic_owner_mark_reopens_passively_then_drains_once(rig, tmp_path, cut):
    ids, original, before, evidence = kill_at_mark(rig, tmp_path, cut)
    reopen(rig)
    found = recover_mark_cut(rig, ids, original, before, cut)
    (tmp_path / "native-mark-cut.json").write_text(
        json.dumps(dict(cut=cut, process=evidence, original=original, **found))
    )


@pytest.mark.parametrize("rig", ["sqlite"], indirect=True)
def test_failed_derived_mark_retries_from_held_owner_on_reopen(rig, tmp_path):
    calls = []

    async def abort(row, runtime, _ctx):
        calls.append(row["id"])
        await runtime.commit(lambda _tx, _row: ABORTED)

    task = replace(definition("failed.work"), abort=abort)
    parent = rig.create(task)
    conv = conversation(rig, parent)
    rig.change(
        parent,
        lambda row: row.update(state={"status": "completing", "outcome": FAILED}),
    )
    child = in_conversation(rig, conv, task)
    before = sqlite_rows(rig.path)
    error = RuntimeError("derived mark refused")

    def refuse(writes):
        rows = task_rows([w.to_tree() for w in writes])
        if child in rows and rows[child]["abortRequested"]:
            raise error

    scheduler = owner(rig, [task])
    rig.storage.before_commit = refuse
    scheduler.resume()
    assert rig.session.wait_closed(timeout=5).kind == "failed"
    assert rig.session.failure is error and calls == []
    reopen(rig)
    assert sqlite_rows(rig.path) == before
    batches = trace(rig)
    states = States(rig)
    scheduler = owner(rig, [task])
    assert batches == []
    scheduler.resume()
    assert states.wait(parent, "terminal")["state"]["outcome"] == FAILED
    asyncio.run(scheduler.apause())
    assert rig.record(child)["state"] == ABORTED and calls == [child]
    (tmp_path / "native-failed-cascade.json").write_text(
        json.dumps(dict(calls=calls, batches=batches))
    )


def assert_fenced_write(rig, monkeypatch, pool, runtime, store):
    tickets = Tickets(rig.session, monkeypatch)
    write = Mock()
    with monkeypatch.context() as patch:
        reads = []
        for name in vars(Storage):
            if not name.startswith("_") and name not in {
                "commit",
                "mint_id",
                "close",
            }:
                read = Mock(wraps=getattr(rig.storage, name))
                patch.setattr(rig.storage, name, read)
                reads.append(read)
        late = pool.submit(asyncio.run, runtime.commit(write))
        tickets.wait(1)
        store.set()
        with pytest.raises(InvocationEnded):
            late.result(5)
        assert all(read.call_count == 0 for read in reads)
    write.assert_not_called()


def assert_tool_results(rig, task_id, phase, batches):
    ending = rig.record(task_id)["state"]["outcome"]
    if phase == "settle":
        assert ending["result"]["kind"] == "model"
    if phase == "execute":
        assert ending["reason"] == "interrupted"
    entries = [
        w["value"]
        for batch in batches
        for w in batch
        if w["type"] == "entry" and w["value"]["kind"] == "pi.tool-result"
    ]
    assert len(entries) == 2
    assert (
        len(
            {
                decode_canonical(row["model"][0]).provider_correlation_id
                for row in entries
            }
        )
        == 2
    )


def hold_builtin_phase(generation, tool, hold, monkeypatch, kind, phase):
    if kind == generation.name:
        generation = replace(generation, phases={**generation.phases, "prepare": hold})
    elif phase == "execute":
        from pipy_harness.native.durable.tool_execution import _Tool

        async def hold_execute(driver, row, runtime, ctx, *args, **kwargs):
            await hold(row, runtime, ctx)

        monkeypatch.setattr(_Tool, "run", hold_execute)
    else:
        tool = replace(tool, phases={**tool.phases, phase: hold})
    return generation, tool


@pytest.mark.parametrize(
    "kind, phase",
    [
        ("pi.generation", "prepare"),
        ("pi.tool", "call"),
        ("pi.tool", "settle"),
        ("pi.tool", "execute"),
    ],
)
def test_builtin_run_is_fenced_and_signalled_by_atomic_owner_mark(
    rig, tmp_path, monkeypatch, kind, phase
):
    from pipy_harness.native.durable import round_lane

    # One held run whose storage reads are counted: its round's other calls
    # would read beside it (DE25e), so they run one at a time here.
    monkeypatch.setattr(round_lane, "ROUND_CONCURRENCY", 1)
    generation, tool, snapshot = definitions(tmp_path)
    scope = definition("mixed.owner")
    parent = rig.create(scope)
    entered, published = threading.Event(), threading.Event()
    cleanup, store = Gate(), threading.Event()
    runs = []

    async def hold(_row, runtime, ctx):
        runs.append(runtime)
        entered.set()
        await ctx.signal.wait()
        assert published.is_set()
        await cleanup.wait()

    generation, tool = hold_builtin_phase(
        generation, tool, hold, monkeypatch, kind, phase
    )
    conv = rig.conversation
    rig.session.commit(
        lambda tx: tx.append_entry(
            conv, message_entry(AgentUserMessage(ProductContent("input")))
        )
    )
    generation_id = in_conversation(rig, conv, generation, encode_canonical(snapshot))
    rig.change(parent, lambda row: row.update(state=waiting(generation_id)))
    scheduler = owner(rig, [scope, generation, tool])
    states = States(rig)
    batches = trace(rig)
    scheduler.resume()
    try:
        assert entered.wait(5), [
            (r.id, r.to_tree()["state"]) for r in scheduler.inspect()
        ]
        (runtime,) = runs

        # Normal model authority admits a root generation and its genuine tool
        # round. Adopt that live round using a Session task replacement while
        # the physical phase is held. Cancellation needs only the new ownership.
        def adopt(tx):
            model, scope_row = (
                tx.task(generation_id).to_tree(),
                tx.task(parent).to_tree(),
            )
            tx.set_task({**model, "owner": parent})
            tx.set_task(
                {
                    **scope_row,
                    "state": {"status": "completing", "outcome": DONE["outcome"]},
                }
            )

        rig.session.commit(adopt)
        affected = {r.id for r in scheduler.inspect()}
        assert generation_id in affected and runtime.task_id in affected
        assert rig.record(runtime.task_id)["kind"] == kind
        initial = {id: rig.record(id) for id in affected}

        def observe(commit):
            rows = task_rows(publication_batch(commit))
            if parent in rows and not published.is_set():
                assert rows.keys() == affected and all(
                    r["abortRequested"] for r in rows.values()
                )
                assert not runtime.signal.cancelled
                published.set()

        rig.session.observe_commits(CommitCallback(observe))
        gate = threading.Event()

        def before(writes):
            if (
                parent in task_rows([w.to_tree() for w in writes])
                and not published.is_set()
            ):
                gate.set()
                assert store.wait(10)

        rig.storage.before_commit = before
        with ThreadPoolExecutor() as pool:
            request = pool.submit(mark, scheduler, parent)
            try:
                assert gate.wait(5)
                assert_fenced_write(rig, monkeypatch, pool, runtime, store)
                assert cleanup.entered.wait(5) and runtime.signal.cancelled
                assert not request.done()
                assert all(
                    rig.record(id) == {**initial[id], "abortRequested": True}
                    for id in affected
                )
            finally:
                store.set()
                cleanup.release.set()
            assert request.result(5) == "marked"
        assert states.wait(parent, "terminal")["state"] == DONE
        asyncio.run(scheduler.apause())
        for id in affected - {parent}:
            assert rig.record(id)["state"]["outcome"]["status"] == "aborted"
        if kind == "pi.tool":
            assert_tool_results(rig, runtime.task_id, phase, batches)
        (tmp_path / "native-mixed.json").write_text(
            json.dumps(
                dict(
                    kind=kind,
                    phase=phase,
                    batches=batches,
                    stored=[
                        [w.to_tree() for w in batch] for batch in rig.storage.commits
                    ],
                )
            )
        )
    finally:
        cleanup.release.set()
        store.set()


def test_new_failure_reaches_running_child_waiting_for_signal(rig):
    entered = threading.Event()
    calls = []

    async def phase(row, runtime, context):
        entered.set()
        await context.signal.wait()
        with pytest.raises(InvocationEnded):
            await runtime.commit(lambda _tx, _row: calls.append("late write"))
        calls.append("signal")

    async def abort(_row, runtime, _ctx):
        calls.append("abort")
        await runtime.commit(lambda _tx, _row: ABORTED)

    parent_task = definition("waiting.owner")
    child_task = replace(definition("waiting.child", phase=phase), abort=abort)
    parent = rig.create(parent_task)
    child = make_child(rig, parent, child_task)
    rig.change(
        parent,
        lambda row: row.update(
            state={"status": "completing", "outcome": DONE["outcome"]}
        ),
    )
    scheduler = owner(rig, [parent_task, child_task])
    states = States(rig)
    scheduler.resume()
    assert entered.wait(5)
    rig.change(
        parent,
        lambda row: row.update(state={"status": "completing", "outcome": FAILED}),
    )
    assert states.wait(parent, "terminal")["state"]["outcome"] == FAILED
    assert rig.record(child)["state"] == ABORTED and calls == ["signal", "abort"]


def test_reparented_active_run_observes_existing_failed_ancestor(rig):
    entered = threading.Event()

    async def hold(_row, _runtime, ctx):
        entered.set()
        await ctx.signal.wait()

    async def abort(_row, runtime, _ctx):
        await runtime.commit(lambda _tx, _row: ABORTED)

    scope = definition("reparent.owner")
    task = replace(definition("reparent.child", phase=hold), abort=abort)
    parent = rig.create(scope)
    # Exact-version drift holds this failed owner while an unrelated run starts.
    make_child(rig, parent, replace(scope, version=2))
    rig.change(
        parent,
        lambda row: row.update(state={"status": "completing", "outcome": FAILED}),
    )
    child = rig.create(task)
    scheduler = owner(rig, [scope, task])
    states = States(rig)
    scheduler.resume()
    assert entered.wait(5)
    rig.change(child, lambda row: row.update(owner=parent))
    assert states.wait(child, "terminal")["state"] == ABORTED
    assert rig.record(parent)["state"] == {"status": "completing", "outcome": FAILED}


@pytest.mark.parametrize("rig", ["sqlite"], indirect=True)
def test_passive_open_preserves_drained_and_late_completing_rows(rig):
    task = definition("reopen.work")
    parent = rig.create(task)
    conv = conversation(rig, parent)
    scheduler = owner(rig, [task])
    held = {"status": "completing", "outcome": DONE["outcome"]}
    rig.change(parent, lambda row: row.update(state=held))
    assert mark(scheduler, parent) == "marked"
    child = in_conversation(rig, conv, task)
    rig.change(child, lambda row: row.update(state=held))
    before = sqlite_rows(rig.path)
    reopen(rig)
    scheduler = owner(rig, [task])
    assert sqlite_rows(rig.path) == before
    states = States(rig)
    scheduler.resume()
    assert states.wait(parent, "terminal")["state"] == DONE
    assert rig.record(child)["abortRequested"] and rig.record(child)["state"] == DONE


def test_late_child_holds_an_already_entered_abort(rig):
    cleanup = Gate()
    seen = []

    async def abort(row, runtime, _ctx):
        seen.append(row["id"])
        if len(seen) == 1:
            await cleanup.wait()
            with pytest.raises(InvocationEnded):
                await runtime.commit(lambda _tx, _row: ABORTED)
        else:
            await runtime.commit(lambda _tx, _row: ABORTED)

    task = replace(definition("late.work"), abort=abort)
    parent = rig.create(task)
    conv = conversation(rig, parent)
    scheduler = owner(rig, [task])
    states = States(rig)
    assert mark(scheduler, parent) == "marked"
    scheduler.resume()
    try:
        assert cleanup.entered.wait(5)
        child = in_conversation(rig, conv, task)
        assert not rig.record(child)["abortRequested"]
    finally:
        cleanup.release.set()
    assert states.wait(parent, "terminal")["state"] == ABORTED
    assert rig.record(child)["state"] == ABORTED and seen == [parent, child, parent]


def test_abort_orders_existing_results_of_a_blocked_tool_round(
    rig, tmp_path, monkeypatch
):
    from generation_support import Wire
    from generation_support import definition as generation_definition
    from owned_completing_support import Passes
    from tool_support import Keyed

    from pipy_harness.native.durable.storage import EntryQuery
    from pipy_harness.native.durable.tool_history import ORDER_DOC, ordered_entries

    generation = generation_definition(tmp_path, Wire(("keyed", "unoffered", "later")))
    invoke = Keyed.invoke

    def terminate_last(port, request, context):
        actual = invoke(port, request, context)
        return replace(actual, terminate=request.tool_name == "later")

    monkeypatch.setattr(Keyed, "invoke", terminate_last)
    # The round a pipy before DE25b held behind its terminate result.
    from test_round_settlement import legacy_hold

    legacy_hold(monkeypatch)
    _generation, tool, snapshot = definitions(tmp_path)
    scope = definition("blocked.owner")
    parent = rig.create(scope)
    conv = rig.conversation
    rig.session.commit(
        lambda tx: tx.append_entry(
            conv, message_entry(AgentUserMessage(ProductContent("input")))
        )
    )
    model = in_conversation(rig, conv, generation, encode_canonical(snapshot))
    rig.change(parent, lambda row: row.update(state=waiting(model)))
    scheduler = owner(rig, [generation, tool, scope])
    passes = Passes(scheduler, monkeypatch)
    scheduler.resume()
    passes.idle()
    assert rig.record(model)["state"]["checkpoint"]["phase"] == "blocked"
    rig.change(model, lambda row: row.update(owner=parent))
    assert mark(scheduler, parent) == "marked"
    states = States(rig)
    scheduler.resume()
    assert states.wait(model, "terminal")["state"]["outcome"]["status"] == "aborted"
    asyncio.run(scheduler.apause())
    entries = rig.session.commit(
        lambda tx: tx.scan_entries(
            EntryQuery({"conversationId": conv, "order": "ascending"}), 100
        )
    ).items
    index = rig.session.snapshot(ORDER_DOC, conversation_id=conv).value.thaw()

    def names(entries):
        return [
            decode_canonical(row.to_tree()["model"][0]).tool_name
            for row in entries
            if row.to_tree()["kind"] == "pi.tool-result"
        ]

    # The unoffered call settles in its own task (DE25a); the transcript
    # holds the results as they completed (DE25e), the round's view in call
    # order.
    assert sorted(names(entries)) == ["keyed", "later", "unoffered"]
    assert names(ordered_entries(entries, index)) == ["keyed", "unoffered", "later"]
