"""DE16e owner marks and real Session FIFO reservations on both stores."""

import asyncio
import json
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import replace
from unittest.mock import Mock

import pytest
from ordinary_abort_active_core_support import CHECKPOINT, Gate
from ordinary_abort_support import ABORTED, mark
from owned_completing_support import DONE, HELD, make_child
from restart_policy_live_support import Tickets, held_line, owner
from task_migration_support import Rig, definition

from pipy_harness.native.durable.scheduler import (
    InvocationEnded,
    UnsupportedTaskExecution,
)
from pipy_harness.native.durable.session_core import CommitCallback
from pipy_harness.native.durable.storage import Storage


@pytest.fixture(params=["memory", "sqlite"])
def rig(request, tmp_path):
    value = Rig(request.param, tmp_path)
    try:
        yield value
    finally:
        value.close()


def batches(rig):
    recorded = []

    def observe(commit):
        recorded.append([w.to_tree() for w in commit.changes])

    rig.session.observe_commits(CommitCallback(observe))
    return recorded


def task_rows(batch):
    return {w["value"]["id"]: w["value"] for w in batch if w["type"] == "task"}


class Publisher:
    """Commit a new task-owner edge and a new conversation-owner edge each time."""

    def __init__(self, rig):
        self.rig = rig
        self.missing = definition("publisher.unregistered")
        self.root = rig.create(self.missing)
        self.stop = threading.Event()
        self.order = []

    def publish(self, label, entered=None, release=None):
        def change(tx):
            self.order.append(("grant", label))
            task = tx.create_task(
                self.missing, label, ownership={"kind": "task", "taskId": self.root}
            )
            tx.create_conversation({"kind": "task", "taskId": task})
            if entered is not None:
                entered.set()
                assert release.wait(10)

        self.rig.session.commit(change)

    def trail(self, label, until):
        self.publish(label)
        if until is not None:
            while not until.is_set() and not self.stop.is_set():
                self.publish("churn")
            self.publish("last")


class Turns:
    """Pause outside the line, then let each genuine reservation queue between writes."""

    def __init__(self, scheduler, publisher, monkeypatch):
        self.gates = [Gate(), Gate()]
        self.results = [Future(), Future()]
        self.publisher = publisher
        self.tickets = Tickets(publisher.rig.session, monkeypatch)
        original = scheduler._reserve
        reconcile = scheduler._reconciled
        self.count = 0

        async def reserve():
            turn = self.count
            self.count += 1
            if turn >= len(self.gates):
                return await original()
            await self.gates[turn].wait()
            reservation = await original()
            self.results[turn].set_result(reservation)
            return reservation

        async def granted(*args):
            publisher.order.append(("grant", f"reserve-{self.count - 1}"))
            return await reconcile(*args)

        monkeypatch.setattr(scheduler, "_reserve", reserve)
        monkeypatch.setattr(scheduler, "_reconciled", granted)

    def bracket(self, pool, turn, until=None):
        gate = self.gates[turn]
        assert gate.entered.wait(10)
        leading, release = threading.Event(), threading.Event()
        before, after = f"before-{turn}", f"after-{turn}"
        first = pool.submit(self.publisher.publish, before, leading, release)
        try:
            assert leading.wait(10)
            base = len(self.tickets.queued)
            gate.release.set()
            self.tickets.wait(base + 1)
            trailing = pool.submit(self.publisher.trail, after, until)
            self.tickets.wait(base + 2)
        finally:
            release.set()
        first.result(10)
        reservation = self.results[turn].result(10)
        return reservation, trailing


class FairRuns:
    def __init__(self, rig):
        self.rig = rig
        self.entries = []
        self.marked = threading.Event()
        self.child_entered = threading.Event()
        self.cleanup, self.control_gate = Gate(), Gate()
        self.run = None
        self.parent_task = definition("fair.owner")
        self.child_task = definition("fair.child", phase=self.child_phase)
        self.control_task = definition("fair.control", phase=self.control_phase)
        self.scheduler = owner(
            rig, [self.parent_task, self.child_task, self.control_task]
        )

    def seed(self):
        self.parent = self.rig.create(self.parent_task)
        self.child = make_child(self.rig, self.parent, self.child_task)
        self.rig.change(self.parent, lambda row: row.update(state=HELD))
        # Version drift holds a real marked leaf through the first free turn.
        make_child(self.rig, self.child, replace(self.child_task, version=2))
        self.control = self.rig.create(self.control_task)

    async def child_phase(self, _row, runtime, ctx):
        self.entries.append(("child", self.marked.is_set()))
        self.run = runtime._invocation
        self.child_entered.set()
        await ctx.signal.wait()
        self.entries.append(("signal", self.marked.is_set()))
        await self.cleanup.wait()

    async def control_phase(self, _row, runtime, _ctx):
        self.entries.append(("control", self.marked.is_set()))
        await self.control_gate.wait()
        await runtime.commit(lambda _tx, _row: DONE)

    def observe(self, commit):
        rows = task_rows([w.to_tree() for w in commit.changes])
        if self.parent in rows and rows[self.parent]["abortRequested"]:
            assert rows[self.child]["abortRequested"]
            assert self.run is None or not self.run.context.signal.cancelled
            self.marked.set()

    def mark_active(self, pool, turns, monkeypatch):
        rig, run = self.rig, self.run
        mark_entered, store_mark = threading.Event(), threading.Event()
        handoff_entered, store_handoff = threading.Event(), threading.Event()

        def hold(batch):
            rows = task_rows([w.to_tree() for w in batch])
            if self.parent in rows and rows[self.parent]["abortRequested"]:
                mark_entered.set()
                assert store_mark.wait(10)
            elif self.child in rows and rows[self.child]["abortRequested"]:
                assert rows[self.child]["state"]["status"] == "pending"
                handoff_entered.set()
                assert store_handoff.wait(10)

        rig.storage.before_commit = hold
        try:
            request = pool.submit(mark, self.scheduler, self.parent)
            assert mark_entered.wait(10)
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
                write = Mock()
                base = len(turns.tickets.queued)
                queued = pool.submit(asyncio.run, self.scheduler._gated(run, write))
                turns.tickets.wait(base + 1)
                assert not self.marked.is_set() and not run.context.signal.cancelled
                store_mark.set()
                with pytest.raises(InvocationEnded):
                    queued.result(10)
                write.assert_not_called()
                assert all(read.call_count == 0 for read in reads)
            assert self.cleanup.entered.wait(10) and ("signal", True) in self.entries
            assert not request.done() and not run.retired.done()
            self.cleanup.release.set()
            assert handoff_entered.wait(10)
            with self.scheduler._guard:
                assert self.scheduler._invocation is run
            assert not run.retired.done() and not turns.gates[1].entered.is_set()
            store_handoff.set()
            assert request.result(10) == "marked" and run.retired.done()
        finally:
            store_mark.set()
            self.cleanup.release.set()
            store_handoff.set()
            rig.storage.before_commit = None


def assert_publication_order(publications, publisher, turn, reserved):
    before, after = f"before-{turn}", f"after-{turn}"
    order = publisher.order
    assert (
        order.index(("grant", before))
        < order.index(("grant", f"reserve-{turn}"))
        < order.index(("grant", after))
    )
    indices = []
    for label in (before, after):
        ((index, batch),) = [
            (i, b)
            for i, b in enumerate(publications)
            if any(row["input"] == label for row in task_rows(b).values())
        ]
        (new_task,) = task_rows(batch).values()
        (conv,) = [w["value"] for w in batch if w["type"] == "conversation"]
        assert (
            new_task["owner"] == publisher.root
            and conv["owner"]["taskId"] == new_task["id"]
        )
        indices.append(index)
    assert indices[0] < indices[1]
    if reserved is not None:
        assert any(
            task_rows(b).get(reserved.task_id, {}).get("state", {}).get("status")
            == "running"
            for b in publications[indices[0] + 1 : indices[1]]
        )


@pytest.mark.parametrize("occupied", [False, True], ids=["free", "child-running"])
def test_first_free_reservation_selects_control(rig, monkeypatch, tmp_path, occupied):
    publications = batches(rig)
    publisher = Publisher(rig)
    case = FairRuns(rig)
    turns = Turns(case.scheduler, publisher, monkeypatch)
    if occupied:
        case.seed()
    case.scheduler.resume()
    with ThreadPoolExecutor(max_workers=4) as pool:
        try:
            initial, trailing = turns.bracket(pool, 0)
            trailing.result(10)
            if occupied:
                assert case.child_entered.wait(10) and initial is case.run
            else:
                assert initial is None and turns.gates[1].entered.wait(10)
                case.seed()
            rig.session.observe_commits(CommitCallback(case.observe))
            if occupied:
                case.mark_active(pool, turns, monkeypatch)
            else:
                assert mark(case.scheduler, case.parent) == "marked"
            assert case.marked.is_set()
            selected, trailing = turns.bracket(pool, 1, case.control_gate.entered)
            assert selected is not None and selected.task_id == case.control, (
                "first free-slot reservation must select the control"
            )
            assert case.control_gate.entered.wait(10)
            trailing.result(10)
            assert_publication_order(publications, publisher, 0, initial)
            assert_publication_order(publications, publisher, 1, selected)
            parent, child = rig.record(case.parent), rig.record(case.child)
            assert parent["abortRequested"] and parent["state"] == HELD
            assert child["abortRequested"] and child["state"] == {
                "status": "pending",
                "checkpoint": CHECKPOINT,
            }
            assert (
                case.entries.count(("control", True)) == 1
                and ("child", True) not in case.entries
            )
            (tmp_path / "fairness.json").write_text(
                json.dumps(
                    dict(
                        order=publisher.order,
                        entries=case.entries,
                        publications=publications,
                    )
                )
            )
        finally:
            publisher.stop.set()
            case.cleanup.release.set()
            case.control_gate.release.set()
            for gate in turns.gates:
                gate.release.set()


@pytest.mark.parametrize("first", ["child", "mark"])
def test_new_conversation_child_and_owner_mark_share_fifo(
    rig, monkeypatch, tmp_path, first
):
    normal = []

    async def phase(row, runtime, _ctx):
        normal.append(row["id"])
        await runtime.commit(lambda _tx, _row: DONE)

    async def abort(_row, runtime, _ctx):
        await runtime.commit(lambda _tx, _row: ABORTED)

    task = replace(definition("barrier.work", phase=phase), abort=abort)
    parent = rig.create(task)
    conv = rig.session.commit(
        lambda tx: tx.create_conversation({"kind": "task", "taskId": parent})
    ).id
    scheduler = owner(rig, [task])
    publications = batches(rig)
    tickets = Tickets(rig.session, monkeypatch)
    actions = {
        "mark": lambda: mark(scheduler, parent),
        "child": lambda: rig.session.commit(
            lambda tx: tx.create_task(
                task, None, ownership={"kind": "conversation"}, conversation_id=conv
            )
        ),
    }
    with ThreadPoolExecutor(max_workers=3) as pool:
        with held_line(rig.session, pool):
            first_job = pool.submit(actions[first])
            tickets.wait(1)
            second_job = pool.submit(actions["mark" if first == "child" else "child"])
            tickets.wait(2)
        results = [first_job.result(10), second_job.result(10)]
    child, marked = results if first == "child" else reversed(results)
    assert marked == "marked"
    (mark_rows,) = [rows for b in publications if parent in (rows := task_rows(b))]
    assert set(mark_rows) == ({parent, child} if first == "child" else {parent})
    assert all(r["abortRequested"] for r in mark_rows.values())

    # Reconciliation must reach a later child before its first reservation.
    visits = []
    candidate = scheduler._candidate

    async def visit(tx, row, *args):
        result = await candidate(tx, row, *args)
        if row["id"] == child and row["state"]["status"] != "terminal":
            visits.append((row["abortRequested"], result is None))
        return result

    monkeypatch.setattr(scheduler, "_candidate", visit)
    control = rig.create(task)
    assert asyncio.run(scheduler.await_task(control)).to_tree()["state"] == DONE
    asyncio.run(scheduler.apause())
    assert visits == [(True, False)]
    assert normal == [control] and rig.record(child)["state"] == ABORTED
    (tmp_path / "native-barrier.json").write_text(
        json.dumps(
            dict(first=first, visits=visits, normal=normal, publications=publications)
        )
    )


def test_mark_walks_terminal_and_conversation_edges_and_cuts_background(rig):
    task = definition("tree.work")
    parent = rig.create(task)
    middle = make_child(rig, parent, task)
    conv = rig.session.commit(
        lambda tx: tx.create_conversation({"kind": "task", "taskId": middle})
    ).id
    child = rig.session.commit(
        lambda tx: tx.create_task(
            task, None, conversation_id=conv, ownership={"kind": "conversation"}
        )
    )
    leaf = make_child(rig, child, task)
    background = rig.session.commit(
        lambda tx: tx.create_task(
            task,
            None,
            ownership={"kind": "conversation"},
            conversation_id=conv,
            background=True,
        )
    )
    builtin = make_child(rig, background, definition("pi.tool"))
    rig.change(middle, lambda row: row.update(state=DONE))
    rig.change(child, lambda row: row.update(state=HELD))
    rig.change(leaf, lambda row: row.update(restarts=2, memos={"key": 3}))
    scheduler = owner(rig, [task])
    before = {
        id: rig.record(id) for id in (parent, middle, child, leaf, background, builtin)
    }
    publications = batches(rig)
    assert mark(scheduler, parent) == "marked"
    (batch,) = publications
    assert set(task_rows(batch)) == {parent, child, leaf}
    for id, prior in before.items():
        if id in task_rows(batch):
            prior.update(abortRequested=True)
            prior.pop("restarts", None)
        assert rig.record(id) == prior
    assert mark(scheduler, parent) == "marked" and len(publications) == 1


def test_mark_scope_includes_staged_edges_and_uses_the_latest_candidate(rig):
    from pipy_harness.native.durable.ordinary_ownership import _capture_async

    task = definition("overlay.work")
    parent = rig.create(task)

    async def query(tx):
        graph = await _capture_async(tx)
        assert graph.owned_targets(parent) is None
        direct = await tx.create_task(
            task, None, ownership={"kind": "task", "taskId": parent}
        )
        conv = await tx.create_conversation({"kind": "task", "taskId": direct})
        nested = await tx.create_task(
            task, None, ownership={"kind": "conversation"}, conversation_id=conv.id
        )
        assert set(graph.owned_targets(parent)) == {direct, nested}
        candidate = next(r for r in tx.staged_tasks() if r.id == nested).to_tree()
        tx.set_task({**candidate, "state": DONE})
        assert graph.owned_targets(parent) == (direct,)

    asyncio.run(rig.session.acommit(query))


@pytest.mark.parametrize("kind", ["staged.work", "pi.tool"])
def test_mark_uses_staged_conversation_child(rig, monkeypatch, kind):
    from pipy_harness.native.durable import ordinary_abort

    parent_task = definition("staged.owner")
    parent = rig.create(parent_task)
    conv = rig.session.commit(
        lambda tx: tx.create_conversation({"kind": "task", "taskId": parent})
    ).id
    scheduler = owner(rig, [parent_task])
    capture = ordinary_abort._capture_async
    added = []

    async def stage(tx, **kwargs):
        graph = await capture(tx, **kwargs)
        added.append(
            await tx.create_task(
                definition(kind),
                None,
                ownership={"kind": "conversation"},
                conversation_id=conv,
            )
        )
        return graph

    monkeypatch.setattr(ordinary_abort, "_capture_async", stage)
    publications = batches(rig)
    before = rig.record(parent)
    if kind == "pi.tool":
        with pytest.raises(UnsupportedTaskExecution, match="live built-in"):
            mark(scheduler, parent)
        assert publications == [] and rig.record(parent) == before
        assert rig.storage.task(added[0]) is None
    else:
        assert mark(scheduler, parent) == "marked"
        (batch,) = publications
        rows = task_rows(batch)
        assert set(rows) == {parent, added[0]} and all(
            r["abortRequested"] for r in rows.values()
        )


@pytest.mark.parametrize("expected", ["marked", "terminal"])
def test_owner_request_returns_while_unrelated_run_keeps_slot(rig, expected):
    gate = Gate()

    async def run(_row, runtime, _ctx):
        await gate.wait()
        await runtime.commit(lambda _tx, _row: DONE)

    other = definition("unrelated", phase=run)
    control = rig.create(other)
    parent_task = definition("scope")
    parent = rig.create(parent_task)
    child = make_child(rig, parent, parent_task)
    if expected == "terminal":
        rig.change(child, lambda row: row.update(state=DONE))
        rig.change(parent, lambda row: row.update(state=DONE))
    scheduler = owner(rig, [other, parent_task])
    scheduler.resume()
    try:
        assert gate.entered.wait(10)
        before = rig.silence()
        with ThreadPoolExecutor() as pool:
            request = pool.submit(mark, scheduler, parent)
            try:
                assert request.result(5) == expected
                if expected == "terminal":
                    rig.assert_silent(before)
                else:
                    assert rig.record(parent)["abortRequested"]
                    assert rig.record(child)["abortRequested"]
                with scheduler._guard:
                    slot = scheduler._invocation
                assert slot.task_id == control and not slot.retired.done()
                assert not slot.mark_published and not slot.context.signal.cancelled
            finally:
                gate.release.set()
    finally:
        gate.release.set()
    assert asyncio.run(scheduler.await_task(control)).to_tree()["state"] == DONE


@pytest.mark.parametrize("backend", ["memory", "sqlite"])
@pytest.mark.parametrize("kind", ["pi.generation", "pi.tool"])
def test_builtin_refusal_preserves_dispatch(tmp_path, backend, kind):
    def schedule(rig, request):
        enters = []
        sibling_gate = Gate()

        async def phase(row, runtime, _ctx):
            enters.append(row["kind"])
            if row["kind"] == "ordinary.sibling":
                await sibling_gate.wait()
            await runtime.commit(lambda _tx, _row: DONE)

        scope = definition("ordinary.parent")
        sibling_task = definition("ordinary.sibling", phase=phase)
        control_task = definition("ordinary.control", phase=phase)
        parent = rig.create(scope)
        sibling = make_child(rig, parent, sibling_task)
        middle = make_child(rig, parent, scope)
        make_child(rig, middle, definition(kind))
        rig.change(middle, lambda row: row.update(state=DONE))
        rig.change(parent, lambda row: row.update(state=HELD))
        control = rig.create(control_task)
        scheduler = owner(rig, [scope, sibling_task, control_task])
        scheduler.resume()
        try:
            assert sibling_gate.entered.wait(10)
            with scheduler._guard:
                slot = scheduler._invocation
            assert slot.task_id == sibling
            before = rig.silence()
            if request:
                with pytest.raises(UnsupportedTaskExecution, match="live built-in"):
                    mark(scheduler, parent)
            rig.assert_silent(before)
            with scheduler._guard:
                assert scheduler._invocation is slot and not slot.mark_published
            assert not slot.context.signal.cancelled and not slot.retired.done()
        finally:
            sibling_gate.release.set()
        assert asyncio.run(scheduler.await_task(control)).to_tree()["state"] == DONE
        assert rig.record(sibling)["state"] == DONE
        return enters

    traces = []
    for request in [False, True]:
        path = tmp_path / str(request)
        path.mkdir()
        rig = Rig(backend, path)
        try:
            traces.append(schedule(rig, request))
        finally:
            rig.close()
    assert traces[0] == traces[1] == ["ordinary.sibling", "ordinary.control"]
